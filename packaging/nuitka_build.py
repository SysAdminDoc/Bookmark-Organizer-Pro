"""Build Bookmark Organizer Pro with Nuitka."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Iterable, List


ROOT_DIR = Path(__file__).resolve().parents[1]
ASSETS_DIR = ROOT_DIR / "assets"
MAIN_SCRIPT = ROOT_DIR / "main.py"
SMOKE_SCRIPT = ROOT_DIR / "packaging" / "nuitka_smoke.py"
# Data files the package reads at runtime. Nuitka compiles modules only, so each
# one has to be named.
PACKAGE_DATA_FILES = (
    Path("bookmark_organizer_pro") / "bootstrap_dependencies.json",
    Path("bookmark_organizer_pro") / "model_catalog.json",
    Path("bookmark_organizer_pro") / "core" / "default_categories.json",
)
# The --release-contract probe reads these from a "release" folder beside the
# package (release_contract.release_directory), where the PyInstaller spec puts
# them too. scripts/package_contract_audit.py writes them before each build.
DEFAULT_METADATA_DIR = ROOT_DIR / "build" / "release_metadata"
RELEASE_METADATA_FILES = ("release_manifest.json", "pylock.toml", "build_identity.json", "sbom.cdx.json")
# Left out of the release by the PyInstaller spec, so they stay out here too.
EXCLUDED_PACKAGES = (
    "matplotlib", "pandas", "scipy", "pytest", "_pytest", "setuptools", "wheel", "pip", "doctest", "unittest",
)
# Data a capability's own dependency reads at runtime that no Nuitka package
# configuration ships: trafilatura's fallback extractor loads justext's stoplists.
EXTRA_DATA_PACKAGES = ("justext",)
# Packages that pick their own submodules by name at runtime, which Nuitka
# can't follow: ijson imports its parser backend with importlib.
DYNAMIC_PACKAGES = ("ijson.backends",)
# The app's own code, the only Python Nuitka compiles to C.
OWN_PACKAGES = frozenset({"bookmark_organizer_pro", "bootstrap_dependencies"})
OWN_DISTRIBUTION = "bookmark-organizer-pro"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "dist" / "nuitka"
DEFAULT_JOBS = 4
APP_NAME = "Bookmark Organizer Pro"
EXE_NAME = "BookmarkOrganizerPro"
SMOKE_EXE_NAME = "BookmarkOrganizerProSmoke"
COMPANY_NAME = "Bookmark Organizer Team"
FILE_DESCRIPTION = "Bookmark Organizer Pro"


def _isolate_data_dir() -> None:
    """Keep the package's logs and settings out of the user's library.

    constants reads BOOKMARK_DATA_DIR once, at its first import, and importing
    the package for its version starts logging into that folder.
    """
    if not os.environ.get("BOOKMARK_DATA_DIR"):
        os.environ["BOOKMARK_DATA_DIR"] = tempfile.mkdtemp(prefix="bop-nuitka-build-")


def _app_version() -> str:
    _isolate_data_dir()
    sys.path.insert(0, str(ROOT_DIR))
    from bookmark_organizer_pro.constants import APP_VERSION
    return APP_VERSION


def _release_manifest(root: Path = ROOT_DIR) -> dict:
    return json.loads((root / "packaging" / "release_manifest.json").read_text(encoding="utf-8"))


def _locked_distributions(root: Path = ROOT_DIR) -> List[str]:
    lock = tomllib.loads((root / "pylock.toml").read_text(encoding="utf-8"))
    names = (str(package.get("name") or "") for package in lock.get("packages", []))
    return [name for name in names if name and name != OWN_DISTRIBUTION]


def _normalized(distribution: str) -> str:
    return distribution.lower().replace("_", "-")


def nuitka_build_tools(manifest: dict) -> dict:
    """The release toolchain, with Nuitka building in place of PyInstaller."""
    tools = {name: version for name, version in manifest["build_tools"].items() if name != "pyinstaller"}
    tools.update(manifest["optional_build_tools"])
    return tools


def prepare_release_metadata(metadata_dir: Path = DEFAULT_METADATA_DIR) -> dict:
    """Check the build environment against the lock and write the embedded metadata."""
    _isolate_data_dir()
    sys.path.insert(0, str(ROOT_DIR))
    from scripts.package_contract_audit import prepare_build_metadata

    return prepare_build_metadata(metadata_dir, build_tools=nuitka_build_tools(_release_manifest()))


# Imports each module named on its command line and prints the top-level
# packages that ended up loaded.
_LOADED_PACKAGES_PROBE = """
import importlib, json, sys
for module in sys.argv[1:]:
    importlib.import_module(module)
print("LOADED " + json.dumps(sorted({name.partition(".")[0] for name in list(sys.modules)})))
"""


def loaded_distributions(
    root: Path = ROOT_DIR, python_executable: str = sys.executable, env: dict | None = None,
) -> List[str]:
    """Locked distributions whose packages the release capabilities load on import.

    Libraries read their own versions as they load (httpx2 does on import).
    Nuitka spots those reads while it analyzes a module but not when it loads
    the module from its cache, and it refuses metadata for a package the build
    leaves out. Importing the capabilities once, in a child process so the
    build doesn't carry them, gives the set that is both needed and present.
    """
    from importlib.metadata import packages_distributions

    modules = [capability["module"] for capability in _release_manifest(root)["runtime_capabilities"]]
    result = subprocess.run(
        [python_executable, "-c", _LOADED_PACKAGES_PROBE, *modules],
        cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=900,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    lines = [line for line in result.stdout.splitlines() if line.startswith("LOADED ")]
    if result.returncode != 0 or not lines:
        raise RuntimeError(f"importing the release capabilities failed: {result.stderr.strip()[-2000:]}")
    owners = packages_distributions()
    loaded = {
        _normalized(distribution)
        for name in json.loads(lines[-1][len("LOADED "):])
        for distribution in owners.get(name, ())
    }
    return [distribution for distribution in _locked_distributions(root) if _normalized(distribution) in loaded]


def _capability_args(root: Path = ROOT_DIR, metadata_distributions: Iterable[str] = ()) -> List[str]:
    """Bundle every runtime capability the --release-contract probe checks.

    The app loads most of them by name (ai.ensure_package, importlib), which
    Nuitka can't follow, and the probe reads each distribution's version from
    its metadata. Package data matches what the PyInstaller spec collects.
    """
    args: List[str] = []
    with_metadata = set()
    for capability in _release_manifest(root)["runtime_capabilities"]:
        module = capability["module"]
        args.append(f"--include-module={module}")
        distribution = capability.get("distribution")
        if distribution:
            args.append(f"--include-package-data={module}")
            args.append(f"--include-distribution-metadata={distribution}")
            with_metadata.add(_normalized(distribution))
    for distribution in metadata_distributions:
        if _normalized(distribution) not in with_metadata:
            args.append(f"--include-distribution-metadata={distribution}")
            with_metadata.add(_normalized(distribution))
    args.extend(f"--include-package={package}" for package in DYNAMIC_PACKAGES)
    args.extend(f"--include-package-data={package}" for package in EXTRA_DATA_PACKAGES)
    args.extend(f"--nofollow-import-to={package}" for package in EXCLUDED_PACKAGES)
    args.extend(f"--noinclude-custom-mode={package}:bytecode" for package in third_party_packages())
    return args


def third_party_packages() -> List[str]:
    """Every installed top-level package except the app's own.

    They ship as bytecode, the way Nuitka already ships the standard library.
    Compiling them to C gains the app nothing, and the provider SDKs alone are
    about 6,000 modules. Nuitka still reads each one in full on its first
    build, then caches what it imports, so later builds need far less memory.
    """
    from importlib.metadata import packages_distributions

    names = set()
    for name, distributions in packages_distributions().items():
        owners = {distribution.lower().replace("_", "-") for distribution in distributions}
        if name.isidentifier() and name not in OWN_PACKAGES and OWN_DISTRIBUTION not in owners:
            names.add(name)
    return sorted(names - set(EXCLUDED_PACKAGES))


def _file_version(version: str) -> str:
    parts = version.split(".")
    return ".".join((*parts, "0")[:4])


def _asset_args(root: Path = ROOT_DIR) -> List[str]:
    assets = root / "assets"
    args: List[str] = []
    for name in ("bookmark_organizer.ico", "bookmark_organizer.png"):
        source = assets / name
        if source.exists():
            args.append(f"--include-data-files={source}=assets/{name}")
    return args


def build_command(
    *,
    mode: str = "onefile",
    target: str = "app",
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    python_executable: str = sys.executable,
    version: str | None = None,
    root: Path = ROOT_DIR,
    jobs: int = DEFAULT_JOBS,
    metadata_dir: Path | None = None,
    low_memory: bool = False,
    metadata_distributions: Iterable[str] = (),
) -> List[str]:
    version = version or _app_version()
    output_dir = Path(output_dir)
    metadata_dir = Path(metadata_dir) if metadata_dir is not None else root / "build" / "release_metadata"
    icon_path = root / "assets" / "bookmark_organizer.ico"
    report_path = output_dir / "compilation-report.xml"
    is_smoke = target == "smoke"
    entrypoint = SMOKE_SCRIPT if is_smoke else MAIN_SCRIPT
    output_filename = SMOKE_EXE_NAME if is_smoke else EXE_NAME
    command = [
        python_executable,
        "-m",
        "nuitka",
        f"--mode={mode}",
        "--assume-yes-for-downloads",
        f"--output-dir={output_dir}",
        f"--output-filename={output_filename}",
        f"--report={report_path}",
        f"--jobs={jobs}",
        f"--product-name={APP_NAME}",
        f"--file-description={FILE_DESCRIPTION}",
        f"--file-version={_file_version(version)}",
        f"--product-version={_file_version(version)}",
        f"--company-name={COMPANY_NAME}",
    ]
    if low_memory:
        # Nuitka packs the onefile payload with zstd level 22 by default, which
        # failed to allocate under a 3 GB cap. This drops it to level 3.
        command.append("--low-memory")
    # Both targets answer --release-contract, so both carry what it checks. The
    # smoke target still skips the desktop UI and its Tk plugin.
    for data_file in PACKAGE_DATA_FILES:
        source = root / data_file
        if not source.is_file():
            raise FileNotFoundError(f"required runtime asset is missing: {source}")
        command.append(f"--include-data-files={source}={data_file.as_posix()}")
    for name in RELEASE_METADATA_FILES:
        command.append(f"--include-data-files={metadata_dir / name}=release/{name}")
    command.extend(_capability_args(root, metadata_distributions))
    if not is_smoke:
        command.extend(
            (
                "--enable-plugin=tk-inter",
                "--include-package=bookmark_organizer_pro",
            )
        )
        # Compiled message catalogs, so a translation can load from the build.
        # They live inside the package: that is the only place a wheel can
        # ship them and the first location i18n.locale_roots() looks.
        catalog_dir = root / "bookmark_organizer_pro" / "locale"
        for catalog in sorted(catalog_dir.glob("*/LC_MESSAGES/*.mo")):
            destination = catalog.relative_to(root).as_posix()
            command.append(f"--include-data-files={catalog}={destination}")
    if sys.platform.startswith("win"):
        console_mode = "force" if is_smoke else "disable"
        command.append(f"--windows-console-mode={console_mode}")
        if icon_path.exists():
            command.append(f"--windows-icon-from-ico={icon_path}")
    command.extend(_asset_args(root))
    command.append(str(entrypoint))
    return command


def quote_command(parts: Iterable[str]) -> str:
    return " ".join(shlex.quote(str(part)) for part in parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Bookmark Organizer Pro with Nuitka")
    parser.add_argument("--mode", choices=("onefile", "standalone"), default="onefile")
    parser.add_argument("--target", choices=("app", "smoke"), default="app")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--jobs", type=int, default=DEFAULT_JOBS, help="Parallel compiler jobs")
    parser.add_argument(
        "--low-memory", action="store_true",
        help="Compress the onefile payload at a lower level so packing fits in less memory",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print the Nuitka command without running it")
    args = parser.parse_args(argv)

    options = dict(
        mode=args.mode,
        target=args.target,
        output_dir=args.output_dir,
        jobs=max(1, args.jobs),
        metadata_dir=DEFAULT_METADATA_DIR,
        low_memory=args.low_memory,
    )
    if args.dry_run:
        print(quote_command(build_command(**options)))
        return 0

    try:
        identity = prepare_release_metadata(DEFAULT_METADATA_DIR)
    except RuntimeError as exc:  # ContractError: the environment drifted from the lock
        print(f"release metadata check failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"release metadata: commit {identity['commit'][:12]} dirty={identity['dirty']} "
        f"lock_verified={identity['lock_verified']}",
        flush=True,
    )
    # The smoke entry point sits in packaging/, so Nuitka would otherwise take
    # the package from site-packages, an editable install of another checkout
    # included. Put this checkout first.
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(ROOT_DIR), env.get("PYTHONPATH")) if part)
    try:
        distributions = loaded_distributions(env=env)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"distribution metadata: {len(distributions)} locked packages", flush=True)
    command = build_command(**options, metadata_distributions=distributions)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    return subprocess.call(command, cwd=ROOT_DIR, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
