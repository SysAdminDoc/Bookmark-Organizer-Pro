"""Packaging helper tests."""

from __future__ import annotations

import ast
import copy
import importlib.util
import json
import re
import shutil
import tomllib
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def _load_nuitka_build():
    path = ROOT / "packaging" / "nuitka_build.py"
    spec = importlib.util.spec_from_file_location("bop_nuitka_build", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _load_nuitka_smoke():
    path = ROOT / "packaging" / "nuitka_smoke.py"
    spec = importlib.util.spec_from_file_location("bop_nuitka_smoke", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _load_package_contract_audit():
    path = ROOT / "scripts" / "package_contract_audit.py"
    spec = importlib.util.spec_from_file_location("bop_package_contract_audit", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _load_release_builder():
    path = ROOT / "scripts" / "build_release.py"
    spec = importlib.util.spec_from_file_location("bop_release_builder", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _load_extension_builder():
    path = ROOT / "scripts" / "build_extension.py"
    spec = importlib.util.spec_from_file_location("bop_extension_builder", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class TestNuitkaBuildHelper(unittest.TestCase):
    def test_command_includes_tk_assets_and_version_metadata(self):
        module = _load_nuitka_build()

        command = module.build_command(
            mode="onefile",
            output_dir=Path("dist/nuitka"),
            python_executable="python",
            version="6.6.22",
            root=ROOT,
        )

        self.assertEqual(command[:3], ["python", "-m", "nuitka"])
        self.assertIn("--mode=onefile", command)
        self.assertIn("--enable-plugin=tk-inter", command)
        self.assertIn("--include-package=bookmark_organizer_pro", command)
        self.assertIn("--jobs=4", command)
        self.assertIn("--file-version=6.6.22.0", command)
        self.assertIn("--product-version=6.6.22.0", command)
        for name in ("bootstrap_dependencies.json", "model_catalog.json", "core/default_categories.json"):
            with self.subTest(data_file=name):
                self.assertIn(
                    f"--include-data-files={ROOT / 'bookmark_organizer_pro' / name}="
                    f"bookmark_organizer_pro/{name}",
                    command,
                )
        self.assertTrue(any(arg.startswith("--include-data-files=") for arg in command))
        self.assertEqual(command[-1], str(ROOT / "main.py"))

    def test_dry_run_prints_command_without_subprocess(self):
        module = _load_nuitka_build()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(sys, "argv", ["nuitka_build.py"]):
                with patch("subprocess.call") as call:
                    result = module.main(["--dry-run", "--output-dir", tmp, "--jobs", "2"])

        self.assertEqual(result, 0)
        call.assert_not_called()

    def test_command_accepts_custom_jobs(self):
        module = _load_nuitka_build()

        command = module.build_command(jobs=2, version="6.6.22", root=ROOT)

        self.assertIn("--jobs=2", command)
        self.assertNotIn("--low-memory", command)
        self.assertIn("--low-memory", module.build_command(version="6.6.22", root=ROOT, low_memory=True))

    def test_smoke_target_uses_console_entrypoint(self):
        module = _load_nuitka_build()

        command = module.build_command(target="smoke", version="6.6.22", root=ROOT)

        self.assertIn("--output-filename=BookmarkOrganizerProSmoke", command)
        self.assertNotIn("--include-package=bookmark_organizer_pro", command)
        self.assertNotIn("--enable-plugin=tk-inter", command)
        if sys.platform.startswith("win"):
            self.assertIn("--windows-console-mode=force", command)
        self.assertEqual(command[-1], str(ROOT / "packaging" / "nuitka_smoke.py"))

    def test_both_targets_bundle_what_the_release_contract_probe_checks(self):
        """The probe imports every manifest capability by name and reads its version.

        Nuitka can't follow ai.ensure_package or importlib, so a build that
        doesn't name the capabilities and their metadata fails the probe.
        """
        module = _load_nuitka_build()
        manifest = json.loads((ROOT / "packaging" / "release_manifest.json").read_text(encoding="utf-8"))
        metadata_dir = ROOT / "build" / "release_metadata"

        for target in ("app", "smoke"):
            command = module.build_command(
                target=target, version="6.6.22", root=ROOT, metadata_dir=metadata_dir,
                metadata_distributions=["httpx2", "requests"],
            )
            for name in ("release_manifest.json", "pylock.toml", "build_identity.json", "sbom.cdx.json"):
                with self.subTest(target=target, metadata=name):
                    self.assertIn(f"--include-data-files={metadata_dir / name}=release/{name}", command)
            for capability in manifest["runtime_capabilities"]:
                with self.subTest(target=target, capability=capability["name"]):
                    self.assertIn(f"--include-module={capability['module']}", command)
                    if capability.get("distribution"):
                        self.assertIn(f"--include-distribution-metadata={capability['distribution']}", command)
            # httpx2 reads its own version on import, and the provider SDKs import httpx2.
            self.assertIn("--include-distribution-metadata=httpx2", command)
            self.assertEqual(command.count("--include-distribution-metadata=requests"), 1)
            # ijson picks its parser backend by name at runtime.
            self.assertIn("--include-package=ijson.backends", command)
            # Only the app's own code is compiled to C. Libraries ship as bytecode.
            self.assertIn("--noinclude-custom-mode=requests:bytecode", command)
            self.assertFalse(any(arg.startswith("--noinclude-custom-mode=bookmark_organizer_pro") for arg in command))

        tools = module.nuitka_build_tools(manifest)
        self.assertNotIn("pyinstaller", tools)
        self.assertEqual(tools["nuitka"], manifest["optional_build_tools"]["nuitka"])
        self.assertEqual(tools["pip"], manifest["build_tools"]["pip"])

    def test_smoke_entrypoint_answers_the_release_contract_probe(self):
        module = _load_nuitka_smoke()
        passing = {"ok": True, "app_version": "6.6.22", "errors": []}
        failing = {"ok": False, "app_version": "6.6.22", "errors": ["capability groq_sdk failed"]}
        target = "bookmark_organizer_pro.release_contract.build_runtime_contract"

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "contract.json"
            with patch(target, return_value=passing), patch("builtins.print"):
                code = module.main(["--release-contract", "--release-contract-output", str(output)])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), passing)

        with patch(target, return_value=failing), patch("builtins.print") as printed:
            self.assertEqual(module.main(["--release-contract"]), 1)
        self.assertEqual(json.loads(printed.call_args.args[0]), failing)

    def test_smoke_entrypoint_version_matches_app(self):
        from bookmark_organizer_pro.constants import APP_NAME, APP_VERSION

        module = _load_nuitka_smoke()

        self.assertEqual(module.APP_NAME, APP_NAME)
        self.assertEqual(module.APP_VERSION, APP_VERSION)

    def test_nuitka_extra_is_declared(self):
        pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('nuitka = ["Nuitka>=4.4,<5.0"]', pyproject_text)

    def test_release_toolchain_can_freeze_a_tk9_interpreter(self):
        """PyInstaller 6.22.0 is the first release that collects Tk 9's renamed DLLs.

        Python 3.14.7 and later ship Tk 9 on Windows, so an older pin builds an
        artifact that cannot open a window.
        """
        manifest = json.loads((ROOT / "packaging" / "release_manifest.json").read_text(encoding="utf-8"))
        pinned = tuple(int(part) for part in manifest["build_tools"]["pyinstaller"].split("."))
        self.assertGreaterEqual(pinned, (6, 22, 0))

        recorded = tuple(int(part) for part in manifest["optional_build_tools"]["nuitka"].split("."))
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        (requirement,) = project["project"]["optional-dependencies"]["nuitka"]
        floor = tuple(int(part) for part in requirement.split(">=")[1].split(",")[0].split("."))
        ceiling = tuple(int(part) for part in requirement.split("<")[1].split("."))
        self.assertGreaterEqual(recorded, floor)
        self.assertLess(recorded, ceiling)

    def test_no_supported_python_is_past_its_end_of_life(self):
        """Every interpreter the manifest names must still get upstream security fixes.

        Dates are the last day of the end-of-life month in the CPython release
        cycle (https://peps.python.org/api/release-cycle.json). A version
        missing from the table fails, so adding one means looking its date up.
        """
        from datetime import date

        end_of_life = {
            "3.11": date(2027, 10, 31),
            "3.12": date(2028, 10, 31),
            "3.13": date(2029, 10, 31),
            "3.14": date(2030, 10, 31),
            "3.15": date(2031, 10, 31),
        }
        manifest = json.loads((ROOT / "packaging" / "release_manifest.json").read_text(encoding="utf-8"))
        supported = [target["python"] for target in manifest["locks"]]
        supported += manifest["unlocked_supported_environments"]["python"]
        self.assertIn("3.14", supported)
        self.assertIn("3.15", supported)
        for version in supported:
            with self.subTest(python=version):
                self.assertIn(version, end_of_life, f"no end-of-life date recorded for Python {version}")
                self.assertGreater(end_of_life[version], date.today(), f"Python {version} is past end of life")

        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        floor = project["project"]["requires-python"].removeprefix(">=")
        self.assertEqual(floor, min(supported, key=lambda v: tuple(int(p) for p in v.split("."))))

    def test_ai_extra_installs_on_python_315_without_packages_that_have_no_build(self):
        """lingua has no sdist and fastembed needs onnxruntime, and neither has a 3.15 wheel.

        Both fall back at runtime, so on 3.15 the extra must leave them out
        rather than fail to resolve.
        """
        from packaging.requirements import Requirement

        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        requirements = [Requirement(item) for item in project["project"]["optional-dependencies"]["ai"]]

        def installed_on(python):
            environment = {"python_version": python, "python_full_version": f"{python}.0"}
            return {
                requirement.name
                for requirement in requirements
                if requirement.marker is None or requirement.marker.evaluate(environment)
            }

        unbuilt = {"lingua-language-detector", "fastembed"}
        self.assertLessEqual(unbuilt, installed_on("3.14"))
        self.assertFalse(unbuilt & installed_on("3.15"))
        self.assertIn("lancedb", installed_on("3.15"))

    def test_vulnerable_updater_is_not_in_release_extras(self):
        pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertNotIn('updates = ["tufup', pyproject_text)
        self.assertNotIn("mcp,updates,sunvalley", pyproject_text)

    def test_every_cloud_provider_sdk_is_declared_locked_and_bundled(self):
        """ai.py imports the provider SDKs on demand, where PyInstaller can't see them.

        Nothing declared them, so 6.14 through 6.16 shipped a Windows app
        where every cloud provider failed with "not installed".
        """
        from packaging.requirements import Requirement

        ai_source = (ROOT / "bookmark_organizer_pro" / "ai.py").read_text(encoding="utf-8")
        imported = {
            distribution: module or distribution
            for distribution, module in re.findall(
                r'ensure_package\("([^"]+)"(?:,\s*"([^"]+)")?\)', ai_source)
        }
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        extras = project["project"]["optional-dependencies"]
        declared = {Requirement(item).name for item in extras["providers"]}
        self.assertEqual(set(imported), declared)
        self.assertIn("providers", Requirement(extras["all"][0]).extras)

        audit = _load_package_contract_audit()
        locked = audit.locked_versions()
        manifest = json.loads(audit.RELEASE_MANIFEST.read_text(encoding="utf-8"))
        capabilities = {
            item["distribution"]: item["module"]
            for item in manifest["runtime_capabilities"] if item.get("distribution")
        }
        spec_text = (ROOT / "packaging" / "bookmark_organizer.spec").read_text(encoding="utf-8")
        hidden_block = spec_text.split("hidden_imports = [", 1)[1].split("\n]", 1)[0]
        for distribution, module in imported.items():
            with self.subTest(sdk=distribution):
                self.assertIn(distribution, locked)
                self.assertEqual(capabilities.get(distribution), module)
                self.assertIn(f"'{module}',", hidden_block)

    def test_sunvalley_extra_is_declared(self):
        pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('sunvalley = ["sv-ttk>=2.6.1,<3.0"]', pyproject_text)

    def test_release_collector_excludes_optional_upstream_mcp_cli(self):
        spec_text = (ROOT / "packaging" / "bookmark_organizer.spec").read_text(encoding="utf-8")

        self.assertIn('name != "mcp.cli"', spec_text)
        self.assertIn("filter_submodules=release_submodule_filter", spec_text)
        self.assertNotIn("'numpy',", spec_text)
        self.assertNotIn("'pydoc',", spec_text)

    def test_updater_bootstrap_doc_covers_trusted_root_and_target_name(self):
        doc_path = ROOT / "docs" / "distribution" / "updater-bootstrap.md"
        if not doc_path.exists():
            self.skipTest("local updater bootstrap documentation is intentionally untracked")
        doc = doc_path.read_text(encoding="utf-8")

        self.assertIn("updates/metadata/root.json", doc)
        self.assertIn("BookmarkOrganizerPro-6.6.11.tar.gz", doc)
        self.assertIn("updates download", doc)
        self.assertIn("updates apply", doc)

    def test_distribution_docs_are_local_only(self):
        durable_docs = [
            ROOT / "README.md",
            ROOT / "ROADMAP.md",
        ]
        structure_doc = ROOT / "docs" / "REPOSITORY_STRUCTURE.md"
        if structure_doc.exists():
            durable_docs.append(structure_doc)
        for path in durable_docs:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(".github/workflows", text, path)
            self.assertNotIn("GitHub Actions", text, path)
        if structure_doc.exists():
            structure = structure_doc.read_text(encoding="utf-8")
            self.assertIn("python -m pytest -q", structure)
            self.assertIn("scripts/release_artifact_smoke.py", structure)

    def test_unshipped_placeholder_ui_paths_are_removed(self):
        removed_modules = [
            ROOT / "bookmark_organizer_pro" / "ui" / "drag_drop.py",
            ROOT / "bookmark_organizer_pro" / "ui" / "widget_grid.py",
            ROOT / "bookmark_organizer_pro" / "ui" / "widget_lists.py",
            ROOT / "bookmark_organizer_pro" / "ui" / "widget_tray.py",
        ]
        for path in removed_modules:
            self.assertFalse(path.exists(), path)

        navigation = (ROOT / "bookmark_organizer_pro" / "ui" / "navigation.py").read_text(encoding="utf-8")
        self.assertNotIn("_visual_mode_toggle", navigation)
        self.assertNotIn("'v':", navigation)

        package_surfaces = [
            ROOT / "README.md",
            ROOT / "requirements.txt",
            ROOT / "pyproject.toml",
            ROOT / "packaging" / "bookmark_organizer.spec",
            ROOT / "scripts" / "build_windows.bat",
            ROOT / "scripts" / "build_unix.sh",
        ]
        for path in package_surfaces:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("pystray", text, path)
            self.assertNotIn("System Tray", text, path)

    def test_release_dependencies_are_generated_from_pyproject_and_locked(self):
        module = _load_package_contract_audit()

        report = module.validate_dependency_contract()

        self.assertGreater(report["direct_dependencies"], 10)
        install_lines = [
            line.strip()
            for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        ]
        self.assertEqual(install_lines, [module.INSTALL_LINE])

    def test_bootstrap_manifest_matches_every_required_pyproject_dependency(self):
        module = _load_package_contract_audit()
        checked_in = json.loads(module.BOOTSTRAP_MANIFEST.read_text(encoding="utf-8"))
        project_data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

        self.assertEqual(checked_in, module.bootstrap_manifest_document())
        self.assertEqual(module.validate_bootstrap_manifest(), 14)
        self.assertEqual(
            {entry["import_name"] for entry in checked_in["dependencies"]},
            {
                "bs4", "soupsieve", "requests", "certifi", "idna", "PIL", "defusedxml",
                "tksheet", "urllib3", "lxml", "lz4", "regex", "ijson", "keyring",
            },
        )
        self.assertEqual(project_data["tool"]["setuptools"]["py-modules"], ["bootstrap_dependencies"])
        self.assertIn(
            "**/*.json",
            project_data["tool"]["setuptools"]["package-data"]["bookmark_organizer_pro"],
        )

    def test_security_relevant_dependency_floors_stay_at_or_above_the_fixed_release(self):
        """R-177: these fixes carry no CVE, so pip-audit cannot hold this line.

        lxml 6.1.3 stops external parameter entities being parsed by default
        even under resolve_entities="internal", regex 2026.8.31 is the published
        build of the four memory-safety fixes listed under 2026.8.30 (that
        version was never released to PyPI), and mcp 1.29.1 applies the 4 MiB
        request body limit to the SSE and OAuth endpoints. All three parse or
        compile input this project takes from users.
        """
        project_data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        requirements = list(project_data["project"]["dependencies"])
        for group in project_data["project"]["optional-dependencies"].values():
            requirements.extend(group)

        floors = {}
        for requirement in requirements:
            name, separator, rest = requirement.partition(">=")
            if not separator:
                continue
            floors[name.strip().lower()] = rest.split(",")[0].strip()

        # R-210: the releases that fixed published advisories. PyPI's feed
        # carries none of the lxml ones, so pip-audit alone missed them.
        required = {
            "lxml": (6, 2, 1),
            "regex": (2026, 8, 31),
            "mcp": (1, 30, 0),
            "fastmcp": (3, 4, 17),
            "pillow": (13, 0, 0),
            "urllib3": (2, 8, 1),
            "certifi": (2026, 10, 19),
            "soupsieve": (4, 0),
        }
        for name, minimum in required.items():
            with self.subTest(dependency=name):
                self.assertIn(name, floors, f"{name} lost its lower bound")
                declared = tuple(int(part) for part in floors[name].split("."))
                self.assertGreaterEqual(
                    declared,
                    minimum,
                    f"{name} floor {floors[name]} is below the release that fixed it",
                )

    def test_bootstrap_module_imports_only_the_standard_library(self):
        tree = ast.parse((ROOT / "bootstrap_dependencies.py").read_text(encoding="utf-8"))
        imported_roots = set()
        process_calls = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_roots.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_roots.add(node.module.split(".", 1)[0])
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "subprocess"
            ):
                process_calls.add(node.func.attr)

        self.assertLessEqual(imported_roots, set(sys.stdlib_module_names) | {"__future__"})
        self.assertEqual(process_calls, {"list2cmdline"})

    def test_main_preflight_reports_each_missing_import_before_package_import(self):
        module = _load_package_contract_audit()
        manifest = module.bootstrap_manifest_document()
        probe = """
import importlib.util
import runpy
import sys

target = sys.argv[1]
original_find_spec = importlib.util.find_spec

class ApplicationImportGuard:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "bookmark_organizer_pro" or fullname.startswith("bookmark_organizer_pro."):
            raise RuntimeError("application package imported before dependency preflight")
        return None

sys.meta_path.insert(0, ApplicationImportGuard())
importlib.util.find_spec = lambda name, package=None: (
    None if name == target else original_find_spec(name, package)
)
runpy.run_path(sys.argv[2], run_name="__main__")
"""
        for dependency in manifest["dependencies"]:
            import_name = dependency["import_name"]
            result = subprocess.run(
                [sys.executable, "-c", probe, import_name, str(ROOT / "main.py")],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            with self.subTest(import_name=import_name):
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(import_name, result.stderr)
                self.assertIn(sys.executable, result.stderr)
                self.assertIn("-m pip install --upgrade --force-reinstall", result.stderr)
                self.assertIn(str(ROOT), result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_frozen_bootstrap_guidance_points_to_the_complete_release_zip(self):
        from bootstrap_dependencies import COMPLETE_RELEASE_URL, repair_message

        message = repair_message(("regex",), frozen=True)

        self.assertIn("regex", message)
        self.assertIn("complete release zip", message)
        self.assertIn(COMPLETE_RELEASE_URL, message)
        self.assertNotIn(" -m pip ", message)

    def test_nuitka_runtime_uses_compiled_module_path_and_frozen_guidance(self):
        import bootstrap_dependencies as bootstrap

        with tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "onefile"
            with (
                patch.object(bootstrap, "__compiled__", object(), create=True),
                patch.object(
                    bootstrap,
                    "__file__",
                    str(bundle_root / "bootstrap_dependencies.py"),
                ),
            ):
                self.assertTrue(bootstrap.is_frozen_runtime())
                self.assertEqual(
                    bootstrap.manifest_path(),
                    bundle_root
                    / "bookmark_organizer_pro"
                    / "bootstrap_dependencies.json",
                )
                message = bootstrap.repair_message(("regex",))

        self.assertIn("complete release zip", message)
        self.assertNotIn(" -m pip ", message)

    def test_importing_the_package_never_exits_the_process(self):
        probe = """
import bookmark_organizer_pro
import bookmark_organizer_pro.cli
import bookmark_organizer_pro.mcp_server
print("imported")
"""
        result = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("imported", result.stdout)

    def test_every_module_in_the_package_imports(self):
        """A name that is undefined when a module loads fails here, in any module.

        Most of the desktop layer has no test of its own, so this is the only
        thing that loads some of it. Tk's default root is turned off first, so a
        module that would make one at import fails instead of opening a window.
        """
        probe = """
import importlib, json, pkgutil, tkinter
tkinter.NoDefaultRoot()
import bookmark_organizer_pro
names = [info.name for info in pkgutil.walk_packages(
    bookmark_organizer_pro.__path__, "bookmark_organizer_pro.")]
failures = []
for name in names:
    try:
        importlib.import_module(name)
    except BaseException as exc:
        failures.append(f"{name}: {type(exc).__name__}: {exc}")
print(json.dumps({"imported": names, "failures": failures}))
"""
        result = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual(report["failures"], [])
        on_disk = {
            ".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")
            for path in (ROOT / "bookmark_organizer_pro").rglob("*.py")
        } - {"bookmark_organizer_pro"}
        self.assertEqual(set(report["imported"]), on_disk)

    def test_package_facade_does_not_call_the_dependency_preflight(self):
        tree = ast.parse((ROOT / "bookmark_organizer_pro" / "__init__.py").read_text(encoding="utf-8"))
        called = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }

        self.assertNotIn("preflight_or_exit", called)
        self.assertNotIn("_preflight_or_exit", called)

    def test_console_scripts_preflight_before_importing_the_package(self):
        """A genuinely absent dependency must reach the guidance, not a traceback.

        Patching importlib.util.find_spec is not enough here: it does not
        affect the real import system, so the application package still imports
        and only the preflight sees the fake absence. This blocks the module on
        sys.meta_path, which is how a missing dependency actually behaves, and
        is the condition that proved a preflight living inside main() is
        unreachable for a console script.
        """
        module = _load_package_contract_audit()
        manifest = module.bootstrap_manifest_document()
        project_data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        probe = """
import importlib
import sys

blocked, target, attribute = sys.argv[1], sys.argv[2], sys.argv[3]


class Blocker:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == blocked or fullname.startswith(blocked + "."):
            raise ModuleNotFoundError(f"No module named {fullname!r}", name=fullname)
        return None


sys.meta_path.insert(0, Blocker())
entry = getattr(importlib.import_module(target), attribute)
raise SystemExit(entry())
"""
        for script, declared in sorted(project_data["project"]["scripts"].items()):
            target, _, attribute = declared.partition(":")
            for dependency in manifest["dependencies"]:
                import_name = dependency["import_name"]
                result = subprocess.run(
                    [sys.executable, "-c", probe, import_name, target, attribute],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                with self.subTest(script=script, import_name=import_name):
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(import_name, result.stderr)
                    self.assertIn(sys.executable, result.stderr)
                    self.assertIn("-m pip install --upgrade --force-reinstall", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertNotIn("ModuleNotFoundError", result.stderr)

    def test_console_scripts_route_through_the_stdlib_only_bootstrap(self):
        project_data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

        for script, declared in project_data["project"]["scripts"].items():
            with self.subTest(script=script):
                self.assertTrue(
                    declared.startswith("bootstrap_dependencies:"),
                    f"{script} imports the application package before the preflight can run",
                )

    def test_release_lock_renders_hash_required_install_input(self):
        module = _load_package_contract_audit()

        requirements = module.locked_requirements_text()

        self.assertIn("lz4==4.4.5 --hash=sha256:", requirements)
        self.assertNotIn("bookmark-organizer-pro==", requirements)
        self.assertTrue(all("--hash=sha256:" in line for line in requirements.splitlines()))

    def test_release_manifest_declares_frozen_runtime_capabilities(self):
        module = _load_package_contract_audit()

        report = module.validate_dependency_contract()
        manifest = json.loads(module.RELEASE_MANIFEST.read_text(encoding="utf-8"))
        capabilities = {item["name"]: item for item in manifest["runtime_capabilities"]}

        self.assertGreater(report["locked_dependencies"], 100)
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(manifest["release_profile"], "all")
        self.assertEqual(capabilities["firefox_jsonlz4"]["distribution"], "lz4")
        self.assertIn("default_categories", capabilities)
        # Read aloud talks to Windows voices through pywin32, which only mcp
        # pulls in, so a frozen build has to prove it can still load it.
        self.assertEqual(capabilities["windows_speech"]["distribution"], "pywin32")

    def test_shipped_categories_clear_the_floor_a_frozen_build_enforces(self):
        from bookmark_organizer_pro.core.default_categories import DEFAULT_CATEGORIES

        module = _load_package_contract_audit()
        manifest = json.loads(module.RELEASE_MANIFEST.read_text(encoding="utf-8"))
        floor = next(
            item for item in manifest["runtime_capabilities"] if item["name"] == "default_categories"
        )
        shipped = sum(len(patterns) for patterns in DEFAULT_CATEGORIES.values())

        # release_contract.py refuses to start a frozen build below these floors,
        # so a pattern cleanup that crosses one breaks the next release.
        self.assertGreaterEqual(len(DEFAULT_CATEGORIES), floor["minimum_categories"])
        self.assertGreaterEqual(shipped, floor["minimum_patterns"])

    def test_release_builder_uses_platform_specific_venv_python(self):
        module = _load_release_builder()

        self.assertEqual(module.venv_python(Path("env"), "win32"), Path("env/Scripts/python.exe"))
        self.assertEqual(module.venv_python(Path("env"), "linux"), Path("env/bin/python"))

    def test_the_folder_build_ships_as_a_zip_that_unpacks_into_one_folder(self):
        """R-271: the onefile build unpacked 660 MB on every start."""
        module = _load_release_builder()
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp)
            program = module.release_executable(dist, onefile=False, platform="win32")
            self.assertEqual(program, dist / "BookmarkOrganizerPro" / "BookmarkOrganizerPro.exe")
            self.assertEqual(
                module.release_executable(dist, onefile=True, platform="win32"),
                dist / "BookmarkOrganizerPro.exe",
            )
            (program.parent / "_internal" / "lingua").mkdir(parents=True)
            program.write_bytes(b"MZ program")
            (program.parent / "_internal" / "lingua" / "models.pyd").write_bytes(b"model")

            archive = module.zip_release_folder(program.parent, "6.16.0", platform="win32")

            self.assertEqual(archive, dist / "BookmarkOrganizerPro-6.16.0-windows-x64.zip")
            with zipfile.ZipFile(archive) as bundle:
                names = set(bundle.namelist())
                self.assertEqual(b"MZ program", bundle.read("BookmarkOrganizerPro/BookmarkOrganizerPro.exe"))
            self.assertIn("BookmarkOrganizerPro/_internal/lingua/models.pyd", names)
            self.assertTrue(all(name.startswith("BookmarkOrganizerPro/") for name in names), names)

    def test_the_zip_is_named_from_the_version_the_release_venv_reads(self):
        """The build interpreter lacks the app's dependencies, so it can't import the package."""
        from bookmark_organizer_pro.constants import APP_VERSION

        module = _load_release_builder()
        self.assertEqual(module.release_version(Path(sys.executable)), APP_VERSION)

    def test_pyinstaller_runtime_hook_guards_multiprocessing(self):
        spec_text = (ROOT / "packaging" / "bookmark_organizer.spec").read_text(encoding="utf-8")
        hook_text = (ROOT / "packaging" / "runtime_hook_multiprocessing.py").read_text(
            encoding="utf-8"
        )

        self.assertIn('RUNTIME_HOOK_MP = SPEC_DIR / "runtime_hook_multiprocessing.py"', spec_text)
        self.assertIn("runtime_hooks=[str(RUNTIME_HOOK_MP)]", spec_text)
        self.assertIn("multiprocessing.freeze_support()", hook_text)
        self.assertIn('"bookmark_organizer_pro/core"', spec_text)
        self.assertIn('"bootstrap_dependencies.json"', spec_text)
        self.assertIn('"release"', spec_text)


class TestExtensionDistribution(unittest.TestCase):
    def test_chromium_and_firefox_manifests_have_explicit_parity_and_api_differences(self):
        module = _load_extension_builder()
        chromium = module.load_manifest("chromium")
        firefox = module.load_manifest("firefox")

        module.validate_manifest("chromium", chromium)
        module.validate_manifest("firefox", firefox)
        module.validate_parity(chromium, firefox)
        self.assertEqual(chromium["background"], {"service_worker": "background.js"})
        self.assertEqual(firefox["background"]["scripts"][-1], "background.js")
        self.assertEqual(firefox["sidebar_action"]["default_panel"], "sidepanel.html")
        self.assertNotIn("sidePanel", firefox["permissions"])
        self.assertNotIn("readingList", firefox["permissions"])
        self.assertIn("browser_specific_settings", firefox)

    def test_mcp_registry_manifest_tracks_the_app_version(self):
        from bookmark_organizer_pro.constants import APP_VERSION

        module = _load_package_contract_audit()
        document = module.validate_mcp_server_json()

        self.assertEqual(document["version"], APP_VERSION)
        self.assertEqual(document["name"], "io.github.sysadmindoc/bookmark-organizer-pro")
        self.assertEqual(document["packages"][0]["identifier"], "bookmark-organizer-pro")
        self.assertEqual(document["packages"][0]["transport"]["type"], "stdio")
        self.assertLessEqual(len(document["description"]), 100)

        # The declared launch command must name a console script that exists,
        # or the registry entry installs and then fails to start.
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        scripts = pyproject["project"]["scripts"]
        declared = [
            argument["value"]
            for argument in document["packages"][0]["runtimeArguments"]
            if argument["type"] == "positional"
        ]
        self.assertEqual(declared, ["bop-mcp"])
        self.assertIn("bop-mcp", scripts)

        broken = copy.deepcopy(document)
        broken["packages"][0]["runtimeArguments"] = [
            {"type": "positional", "valueHint": "console_script", "value": "not-a-script"}
        ]
        original = module.MCP_SERVER_JSON.read_text(encoding="utf-8")
        try:
            module.MCP_SERVER_JSON.write_text(json.dumps(broken), encoding="utf-8")
            with self.assertRaises(module.ContractError):
                module.validate_mcp_server_json()
        finally:
            module.MCP_SERVER_JSON.write_text(original, encoding="utf-8")

        original = module.MCP_SERVER_JSON.read_text(encoding="utf-8")
        stale = json.loads(original)
        stale["version"] = "0.0.1"
        try:
            module.MCP_SERVER_JSON.write_text(json.dumps(stale), encoding="utf-8")
            with self.assertRaises(module.ContractError):
                module.validate_mcp_server_json()
        finally:
            module.MCP_SERVER_JSON.write_text(original, encoding="utf-8")

    def test_firefox_version_floors_match_the_data_collection_key(self):
        """R-137. The disclosure key was declared under strict_min_version 121,
        which web-ext rejects outright on the pinned version and warns about on
        current ones, because Firefox only reads the key from 140 and Firefox
        for Android from 142. The gate never caught it: the Firefox smoke is not
        part of the suite, and the pinned web-ext was old enough that the whole
        lint failed on a different error first."""
        module = _load_extension_builder()
        firefox = module.load_manifest("firefox")
        settings = firefox["browser_specific_settings"]

        self.assertGreaterEqual(
            module._version_tuple(settings["gecko"]["strict_min_version"]),
            module.DATA_COLLECTION_MIN_DESKTOP,
        )
        self.assertGreaterEqual(
            module._version_tuple(settings["gecko_android"]["strict_min_version"]),
            module.DATA_COLLECTION_MIN_ANDROID,
        )

        for broken in (
            {"gecko": {"strict_min_version": "121.0"}, "gecko_android": {"strict_min_version": "142.0"}},
            {"gecko": {"strict_min_version": "140.0"}},
            {"gecko": {"strict_min_version": "140.0"}, "gecko_android": {"strict_min_version": "141.0"}},
        ):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                module.validate_data_collection_floors(broken)

        module.validate_data_collection_floors(settings)

    def test_firefox_smoke_pins_a_web_ext_that_knows_the_disclosure_key(self):
        """web-ext 8.9.0 called data_collection_permissions reserved and failed
        the whole lint, so the Firefox gate had been red since the key landed."""
        source = (
            Path(__file__).resolve().parents[1] / "scripts/extension_firefox_smoke.py"
        ).read_text(encoding="utf-8")
        match = re.search(r'WEB_EXT_VERSION = "(\d+)\.(\d+)\.(\d+)"', source)
        self.assertIsNotNone(match, "the smoke must pin an explicit web-ext version")
        major, minor, _patch = (int(part) for part in match.groups())
        self.assertGreaterEqual((major, minor), (10, 0), "web-ext is too old to lint the manifest")

    def test_firefox_manifest_declares_data_collection_consent(self):
        module = _load_extension_builder()
        firefox = module.load_manifest("firefox")
        declared = firefox["browser_specific_settings"]["gecko"]["data_collection_permissions"]

        # Saving always transmits bookmark data to the local API; page content is
        # only sent when the user ticks the per-save snapshot capture box, and
        # every tab's address only once the saved-page mark is turned on.
        self.assertEqual(declared["required"], ["bookmarksInfo"])
        self.assertEqual(declared["optional"], ["websiteContent", "browsingActivity"])

        stripped = copy.deepcopy(firefox)
        del stripped["browser_specific_settings"]["gecko"]["data_collection_permissions"]
        with self.assertRaises(ValueError):
            module.validate_manifest("firefox", stripped)

        for invalid in (
            {"required": []},
            {"required": ["none", "bookmarksInfo"]},
            {"required": ["technicalAndInteraction"]},
            {"required": ["notARealDataType"]},
            {"required": ["bookmarksInfo"], "optional": ["none"]},
            {"required": ["bookmarksInfo"], "optional": ["bookmarksInfo"]},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                module.validate_data_collection_permissions(invalid)

        module.validate_data_collection_permissions({"required": ["none"]})
        module.validate_data_collection_permissions(
            {"required": ["bookmarksInfo"], "optional": ["technicalAndInteraction"]}
        )

    def test_extension_builder_emits_deterministic_isolated_artifacts(self):
        module = _load_extension_builder()
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "extension"
            first = module.build_target("firefox", output)
            second = module.build_target("firefox", output)
            chromium = module.build_target("chromium", output)

            self.assertEqual(first["sha256"], second["sha256"])
            self.assertTrue(str(first["archive"]).endswith(".xpi"))
            self.assertTrue(str(chromium["archive"]).endswith(".zip"))
            built = Path(str(first["directory"]))
            manifest = json.loads((built / "manifest.json").read_text(encoding="utf-8"))
            self.assertIn("sidebar_action", manifest)
            self.assertFalse((built / "manifest.firefox.json").exists())
            with zipfile.ZipFile(str(first["archive"])) as archive:
                self.assertIn("manifest.json", archive.namelist())
                self.assertNotIn("manifest.firefox.json", archive.namelist())

    def test_firefox_smoke_uses_clean_profile_and_records_runtime_limitation(self):
        smoke = (ROOT / "scripts" / "extension_firefox_smoke.py").read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        background = (ROOT / "browser-extension" / "background.js").read_text(encoding="utf-8")

        self.assertIn('PROFILE_MARKER = "Creating new Firefox profile"', smoke)
        self.assertIn('INSTALL_MARKER = "as a temporary add-on"', smoke)
        self.assertNotIn('"--firefox-profile"', smoke)
        self.assertIn('"status": "unavailable"', smoke)
        self.assertIn("chrome.readingList", readme)
        self.assertIn("status 2", readme)
        self.assertIn('typeof importScripts === "function"', background)
        self.assertIn("api.sidebarAction.open", background)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the extension journal harness")
    def test_extension_save_journal_is_deduplicated_retryable_and_recoverable(self):
        shared = ROOT / "browser-extension" / "shared.js"
        harness = r"""
const fs = require("fs");
const vm = require("vm");
const state = {};
const control = { mode: "503" };
const local = {
  async get(keys) {
    const result = {};
    for (const [key, fallback] of Object.entries(keys || {})) {
      result[key] = Object.prototype.hasOwnProperty.call(state, key) ? state[key] : fallback;
    }
    return result;
  },
  async set(values) { Object.assign(state, values); }
};
const chrome = {
  storage: { local },
  runtime: {
    sendMessage: async message => ({ ok: true, config: { apiPort: 8765, apiToken: "token" } }),
    getURL: path => path
  }
};
const fetch = async () => {
  if (control.mode === "throw") throw new Error("offline");
  return { status: Number(control.mode), json: async () => ({}) };
};
const context = vm.createContext({ chrome, console, fetch, Date, Math, URL, Blob, control });
context.globalThis = context;
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`(async () => {
  const config = { apiPort: 8765, apiToken: "token" };
  const first = await saveBookmarkPayload(
    { url: "https://example.com", title: "Popup title" }, config, { source: "popup" }
  );
  control.mode = "throw";
  const second = await saveBookmarkPayload(
    { url: "https://example.com", title: "Sidebar title" }, config, { source: "side_panel" }
  );
  const pending = await getPendingSaves();
  const cleared = await clearPendingSaves();
  const snapshot = await getClearedPendingSaves();
  const restored = await restoreClearedPendingSaves();
  const restoredQueue = await getPendingSaves();
  control.mode = "409";
  const retry = await retryPendingSaves();
  globalThis.result = { first, second, pending, cleared, snapshot, restored, retry,
    restoredQueue, remaining: await getPendingSaves() };
})()`, context)
  .then(() => process.stdout.write(JSON.stringify(context.result)))
  .catch(error => { console.error(error); process.exitCode = 1; });
"""
        completed = subprocess.run(
            ["node", "-e", harness, str(shared)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertTrue(result["first"]["queued"])
        self.assertTrue(result["second"]["queued"])
        self.assertEqual(len(result["pending"]), 1)
        self.assertEqual(result["pending"][0]["source"], "side_panel")
        self.assertEqual(result["pending"][0]["payload"]["title"], "Sidebar title")
        self.assertIn("created_at", result["pending"][0])
        # R-159 removed the confirmation: the clear is undoable from the same
        # panel, so it acts immediately and this used to assert the opposite.
        self.assertEqual((result["cleared"], result["restored"]), (1, 1))
        self.assertEqual(len(result["snapshot"]["items"]), 1)
        # Restore returns the entry with its retry metadata, not a bare URL.
        self.assertEqual(result["restoredQueue"], result["pending"])
        self.assertEqual(result["retry"], {"attempted": 1, "resolved": 1, "remaining": 0})
        self.assertEqual(result["remaining"], [])

    def test_extension_queue_ui_exposes_rows_export_and_undo(self):
        for name in ("popup.html", "sidepanel.html"):
            html = (ROOT / "browser-extension" / name).read_text(encoding="utf-8")
            for control in ("pendingList", "exportPending", "clearPending", "restorePending"):
                self.assertIn(f'id="{control}"', html)
        for name in ("popup.js", "sidepanel.js"):
            source = (ROOT / "browser-extension" / name).read_text(encoding="utf-8")
            # The clear is undoable from the same panel, so it must not stop to
            # ask. This asserted the presence of the prompt before R-159.
            self.assertNotIn("globalThis.confirm", source)
            self.assertIn("renderPendingSaves", source)
            self.assertIn("exportPendingSaves", source)
            self.assertIn("restoreClearedPendingSaves", source)

    def test_public_product_counts_match_live_surfaces(self):
        module = _load_package_contract_audit()

        self.assertEqual(module.validate_product_claims(), module.live_product_claims())

    def test_desktop_copy_uses_real_plurals_not_the_parenthesised_shorthand(self):
        """"5 bookmark(s)" reads as unfinished product copy. `pluralize` and
        `format_plural` pick the right word, so the shorthand has no reason to
        reappear anywhere a person reads: desktop, CLI, or command history.

        Only string literals are searched. Matching raw lines flagged
        `fromisoformat(s)` and `len(s)`, which are calls, not copy.

        The allowed fragments are strings that are not product copy either: the
        http(s) scheme name, a regex alternation, and the model prompt in the
        citation summarizer, whose wording is tuned and not read by anyone.
        """
        import ast

        root = Path(__file__).resolve().parents[1]
        package = root / "bookmark_organizer_pro"
        allowed_fragments = (
            "http(s)",
            r"paper(s)?",
            "supporting chunk(s) using the form",
        )
        offenders = []

        targets = sorted(package.rglob("*.py"))
        targets.append(root / "scripts" / "visual_regression_smoke.py")
        for source in targets:
            relative = source.relative_to(root).as_posix()
            text = source.read_text(encoding="utf-8")
            if "(s)" not in text:
                continue
            for node in ast.walk(ast.parse(text, filename=relative)):
                if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                    continue
                if "(s)" not in node.value:
                    continue
                if any(fragment in node.value for fragment in allowed_fragments):
                    continue
                offenders.append(f"{relative}:{node.lineno}: {node.value.strip()[:90]}")

        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_no_shown_count_has_its_noun_built_in_python(self):
        """`pluralize(x, "broken link")` only knows English, and a caller that
        hands its result to a label or a translator leaves "broken link" out of
        the catalogue. `format_plural` puts both wordings in it.

        A log line is the one place left for `pluralize`, because log text is
        never translated. Everything else ends up in front of a person.
        """
        import ast

        root = Path(__file__).resolve().parents[1]
        offenders = []

        for source in sorted((root / "bookmark_organizer_pro").rglob("*.py")):
            text = source.read_text(encoding="utf-8")
            if "pluralize(" not in text:
                continue
            relative = source.relative_to(root).as_posix()
            calls = [
                node for node in ast.walk(ast.parse(text, filename=relative))
                if isinstance(node, ast.Call)
            ]
            logged = {
                id(child)
                for call in calls
                if isinstance(call.func, ast.Attribute)
                and getattr(call.func.value, "id", None) in {"log", "logger"}
                for child in ast.walk(call)
            }
            offenders += [
                f"{relative}:{call.lineno}" for call in calls
                if "pluralize" in {
                    getattr(call.func, "id", None), getattr(call.func, "attr", None),
                }
                and id(call) not in logged
            ]

        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_product_strings_avoid_em_and_en_dashes(self):
        """The writing rule covers anything a person reads, which includes the
        strings the desktop, the CLI, and the dialogs render.

        Three uses stay, and none of them are prose: log lines, which the rule
        exempts along with comments and test names; a lone dash standing in for
        an empty table cell, which is a glyph for "no value"; and a numeric
        range written "{start}-{end}", which is the one job an en dash has.

        The exemptions are deliberately narrow. Matching a stripped value let
        " - ".join(...) through, and exempting everything under a log call let
        log.debug(self._set_status("...")) through with it, so a placeholder
        now has to be the entire string and only a log call's own direct
        arguments count as logged.
        """
        import ast

        root = Path(__file__).resolve().parents[1]
        dashes = ("\u2014", "\u2013")
        placeholders = {"\u2014", "\u2013"}
        offenders = []

        targets = sorted((root / "bookmark_organizer_pro").rglob("*.py"))
        targets += sorted((root / "scripts").rglob("*.py"))
        benchmarks = root / "benchmarks"
        if benchmarks.is_dir():
            targets += sorted(benchmarks.rglob("*.py"))
        targets.append(root / "main.py")

        def direct_string_args(call):
            """The strings this call itself passes, not everything beneath it."""
            for argument in list(call.args) + [kw.value for kw in call.keywords]:
                if isinstance(argument, ast.Constant):
                    yield argument
                elif isinstance(argument, ast.JoinedStr):
                    for piece in argument.values:
                        if isinstance(piece, ast.Constant):
                            yield piece

        for source in targets:
            text = source.read_text(encoding="utf-8")
            if not any(dash in text for dash in dashes):
                continue
            relative = source.relative_to(root).as_posix()
            tree = ast.parse(text, filename=relative)

            docstrings = set()
            logged = set()
            for node in ast.walk(tree):
                body = getattr(node, "body", None)
                if isinstance(
                    node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                ) and body:
                    first = body[0]
                    if (
                        isinstance(first, ast.Expr)
                        and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str)
                    ):
                        docstrings.add(id(first.value))
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "log"
                    and node.func.attr in {"debug", "info", "warning", "error", "exception", "critical"}
                ):
                    for argument in direct_string_args(node):
                        logged.add(id(argument))

            for node in ast.walk(tree):
                if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                    continue
                value = node.value
                if not any(dash in value for dash in dashes):
                    continue
                if id(node) in docstrings or id(node) in logged:
                    continue
                if value in placeholders:
                    continue
                if any(f"}}{dash}{{" in value for dash in dashes):
                    continue
                if source.name == "ai_tools.py" and value.startswith(r"\s*[|"):
                    continue
                offenders.append(f"{relative}:{node.lineno}: {value.strip()[:90]}")

        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_shipping_docs_avoid_em_and_en_dashes(self):
        """README and the changelog are both read by users, and the newest
        changelog section is reused verbatim as release notes, so the whole of
        both files follows the project's writing rule. R-144 backfilled the
        older changelog sections, so this now covers each file end to end
        instead of only the section at the top."""
        root = Path(__file__).resolve().parents[1]
        offenders = []

        for name in ("README.md", "CHANGELOG.md"):
            text = (root / name).read_text(encoding="utf-8")
            for number, line in enumerate(text.splitlines(), 1):
                if "—" in line or "–" in line:
                    offenders.append(f"{name}:{number}: {line.strip()[:90]}")

        self.assertEqual(offenders, [], "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
