import subprocess
import sys
import json
import hashlib
from pathlib import Path

from scripts import release_artifact_smoke as smoke
from bookmark_organizer_pro import release_contract


def _artifact(tmp_path: Path) -> Path:
    path = tmp_path / ("BookmarkOrganizerPro.exe" if sys.platform.startswith("win") else "BookmarkOrganizerPro")
    path.write_bytes(b"0" * 1_000_001)
    return path


def test_default_artifact_is_the_folder_build_when_one_exists(tmp_path: Path):
    onefile = tmp_path / "dist" / "BookmarkOrganizerPro.exe"
    folder_build = tmp_path / "dist" / "BookmarkOrganizerPro" / "BookmarkOrganizerPro.exe"
    onefile.parent.mkdir(parents=True)
    onefile.write_bytes(b"old onefile build")

    assert smoke.default_artifact(tmp_path, "win32") == onefile

    folder_build.parent.mkdir()
    folder_build.write_bytes(b"folder build")

    assert smoke.default_artifact(tmp_path, "win32") == folder_build


def _contract(version: str = "6.11.0", *, dirty: bool = False) -> dict:
    return {
        "ok": True,
        "app_version": version,
        "commit": "a" * 40,
        "dirty": dirty,
        "release_profile": "all",
        "sbom_components": 119,
        "errors": [],
        "capabilities": {
            "default_categories": {"available": True, "categories": 48, "patterns": 7550},
        },
    }


def test_release_artifact_smoke_accepts_expected_version(tmp_path: Path):
    artifact = _artifact(tmp_path)

    def runner(*args, **kwargs):
        command = args[0]
        stdout = json.dumps(_contract()) if "--release-contract" in command else "Bookmark Organizer Pro v6.11.0\n"
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    result = smoke.smoke_artifact(artifact, expected_version="6.11.0", runner=runner)

    assert result.returncode == 0
    assert result.stdout == "Bookmark Organizer Pro v6.11.0"
    assert result.contract["sbom_components"] == 119


def test_release_artifact_smoke_rejects_wrong_version(tmp_path: Path):
    artifact = _artifact(tmp_path)

    def runner(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 0, stdout="Bookmark Organizer Pro v0.0.0\n", stderr="")

    try:
        smoke.smoke_artifact(artifact, expected_version="6.11.0", runner=runner)
    except smoke.ReleaseArtifactSmokeError as exc:
        assert "unexpected version" in str(exc)
    else:
        raise AssertionError("wrong artifact version should fail smoke")


def test_release_artifact_smoke_rejects_failed_runtime_contract(tmp_path: Path):
    artifact = _artifact(tmp_path)

    def runner(*args, **kwargs):
        command = args[0]
        if "--release-contract" in command:
            contract = _contract()
            contract["ok"] = False
            contract["errors"] = ["capability firefox_jsonlz4 failed"]
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps(contract), stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="Bookmark Organizer Pro v6.11.0\n", stderr="")

    try:
        smoke.smoke_artifact(artifact, expected_version="6.11.0", runner=runner)
    except smoke.ReleaseArtifactSmokeError as exc:
        assert "firefox_jsonlz4" in str(exc)
    else:
        raise AssertionError("failed runtime capability contract should fail smoke")


def test_release_artifact_smoke_rejects_missing_or_tiny_artifact(tmp_path: Path):
    try:
        smoke.check_artifact_file(tmp_path / "missing.exe")
    except smoke.ReleaseArtifactSmokeError as exc:
        assert "does not exist" in str(exc)
    else:
        raise AssertionError("missing artifact should fail smoke")

    tiny = tmp_path / "tiny.exe"
    tiny.write_bytes(b"small")
    try:
        smoke.check_artifact_file(tiny)
    except smoke.ReleaseArtifactSmokeError as exc:
        assert "unexpectedly small" in str(exc)
    else:
        raise AssertionError("tiny artifact should fail smoke")


def test_release_notices_carry_every_locked_package_and_the_runtime_licenses(tmp_path: Path):
    import importlib.metadata as metadata

    from scripts import third_party_notices as notices

    locked = [("packaging", metadata.version("packaging")), ("pytest", metadata.version("pytest"))]
    lock = tmp_path / "pylock.toml"
    lock.write_text("".join(
        f'[[packages]]\nname = "{name}"\nversion = "{version}"\n\n' for name, version in locked
    ) + '[[packages]]\nname = "bookmark-organizer-pro"\n', encoding="utf-8")
    folder = tmp_path / "BookmarkOrganizerPro"
    folder.mkdir()
    text = notices.build_notices(notices.locked_packages(lock))
    (folder / notices.NOTICES_NAME).write_text(text, encoding="utf-8")

    assert "CPython" in text and "Python Software Foundation" in text
    assert "Tcl/Tk" in text
    assert "MIT" in text.split(notices.entry_header("pytest", locked[1][1]))[1]
    try:
        smoke.check_release_notices(folder, lock)
    except smoke.ReleaseArtifactSmokeError as exc:
        assert "LICENSE.txt" in str(exc)
    else:
        raise AssertionError("a release without LICENSE.txt should fail")

    (folder / "LICENSE.txt").write_text("MIT", encoding="utf-8")
    assert smoke.check_release_notices(folder, lock) == 2

    (folder / notices.NOTICES_NAME).write_text(
        text.replace(notices.entry_header("pytest", locked[1][1]), "pytest"), encoding="utf-8")
    try:
        smoke.check_release_notices(folder, lock)
    except smoke.ReleaseArtifactSmokeError as exc:
        assert f"pytest {locked[1][1]}" in str(exc)
    else:
        raise AssertionError("a locked package without an entry should fail")


def test_notices_read_license_files_kept_beside_the_code(tmp_path: Path):
    """onnxruntime's wheel keeps LICENSE and ThirdPartyNotices.txt in its package folder only."""
    import importlib.metadata as metadata

    from scripts import third_party_notices as notices

    package = tmp_path / "fakeort"
    info = tmp_path / "fakeort-1.0.dist-info"
    (package / "capi").mkdir(parents=True)
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: fakeort\nVersion: 1.0\nLicense: MIT License\n",
                                   encoding="utf-8")
    files = {
        "fakeort/LICENSE": "MIT License\nCopyright (c) Example Corp.",
        "fakeort/ThirdPartyNotices.txt": "Redistributions in binary form must reproduce the above copyright notice",
        "fakeort/copyright.py": "COPYRIGHT_YEAR = 2026",
        "fakeort/capi/LICENSE": "a vendored module's own license",
        "fakeort-1.0.dist-info/LICENSE": "MIT License\n  Copyright (c) Example Corp.",
    }
    for relative, body in files.items():
        (tmp_path / relative).write_text(body, encoding="utf-8")
    (info / "RECORD").write_text("".join(f"{relative},,\n" for relative in files) + "fakeort-1.0.dist-info/RECORD,,\n",
                                 encoding="utf-8")

    entry = notices.package_entry("fakeort", "1.0", metadata.PathDistribution(info))

    assert "--- fakeort/ThirdPartyNotices.txt ---" in entry
    assert "Redistributions in binary form must reproduce" in entry
    assert entry.count("Copyright (c) Example Corp.") == 1
    assert "COPYRIGHT_YEAR" not in entry
    assert "vendored module's own license" not in entry
    assert "ships no license file" not in entry


def test_runtime_contract_validates_embedded_categories_lock_and_sbom(tmp_path: Path):
    lock = b'lock-version = "1.0"\n'
    (tmp_path / "pylock.toml").write_bytes(lock)
    (tmp_path / "release_manifest.json").write_text(json.dumps({
        "schema_version": 2,
        "runtime_capabilities": [{
            "name": "default_categories",
            "module": "bookmark_organizer_pro.core.default_categories",
            "minimum_categories": 48,
            "minimum_patterns": 7500,
        }],
    }), encoding="utf-8")
    (tmp_path / "build_identity.json").write_text(json.dumps({
        "schema_version": 1,
        "app_version": release_contract.APP_VERSION,
        "commit": "b" * 40,
        "dirty": False,
        "release_profile": "all",
        "lock_sha256": hashlib.sha256(lock).hexdigest(),
        "lock_verified": True,
        "dependency_versions": {},
    }), encoding="utf-8")
    (tmp_path / "sbom.cdx.json").write_text(json.dumps({
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "components": [],
    }), encoding="utf-8")

    report = release_contract.build_runtime_contract(tmp_path)

    assert report["ok"] is True
    assert report["capabilities"]["default_categories"]["categories"] == 48
    assert report["capabilities"]["default_categories"]["patterns"] >= 7500
