"""Build a reproducible Bookmark Organizer Pro artifact in an isolated venv."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import package_contract_audit as audit


DEFAULT_VENV = ROOT / "build" / "release-venv"
DEFAULT_WORK = ROOT / "build" / "pyinstaller"
DEFAULT_DIST = ROOT / "dist"


class ReleaseBuildError(RuntimeError):
    """Raised when the isolated release build contract cannot be satisfied."""


def venv_python(path: Path, platform: str = sys.platform) -> Path:
    scripts = "Scripts" if platform.startswith("win") else "bin"
    executable = "python.exe" if platform.startswith("win") else "python"
    return Path(path) / scripts / executable


def release_executable(dist_dir: Path, *, onefile: bool, platform: str = sys.platform) -> Path:
    """Where PyInstaller leaves the program for the chosen build mode."""
    name = "BookmarkOrganizerPro.exe" if platform.startswith("win") else "BookmarkOrganizerPro"
    return Path(dist_dir) / name if onefile else Path(dist_dir) / "BookmarkOrganizerPro" / name


def zip_release_folder(folder: Path, version: str, platform: str = sys.platform) -> Path:
    """Zip a folder build with the folder itself at the top, ready to unpack anywhere."""
    folder = Path(folder)
    suffix = "windows-x64" if platform.startswith("win") else platform
    archive = folder.parent / f"BookmarkOrganizerPro-{version}-{suffix}.zip"
    archive.unlink(missing_ok=True)
    built = shutil.make_archive(
        str(archive.with_suffix("")), "zip", root_dir=folder.parent, base_dir=folder.name
    )
    return Path(built)


def release_version(python: Path) -> str:
    """The app version, read by the release venv's interpreter.

    The package needs its dependencies to import, and only the release venv
    has them, so the interpreter running this script can't import it.
    """
    return subprocess.run(
        [str(python), "-c", "from bookmark_organizer_pro.constants import APP_VERSION; print(APP_VERSION)"],
        cwd=ROOT, text=True, capture_output=True, check=True,
    ).stdout.strip()


def _run(command: Sequence[str | Path], *, env: dict[str, str] | None = None) -> None:
    subprocess.run([str(part) for part in command], cwd=ROOT, env=env, check=True)


def write_license_files(python: Path, folder: Path) -> None:
    """Put the app's LICENSE and the third-party notices next to the program.

    The notices come from the release venv's interpreter, since only it has
    the locked distributions PyInstaller bundled.
    """
    from scripts.third_party_notices import NOTICES_NAME

    folder = Path(folder)
    shutil.copyfile(ROOT / "LICENSE", folder / "LICENSE.txt")
    _run([python, "scripts/third_party_notices.py", "--output", folder / NOTICES_NAME])


def _is_clean_worktree() -> bool:
    result = subprocess.run(
        ["git", "status", "--porcelain"], cwd=ROOT, text=True, capture_output=True, check=True
    )
    return not result.stdout.strip()


def build_release(
    *,
    venv_dir: Path = DEFAULT_VENV,
    work_dir: Path = DEFAULT_WORK,
    dist_dir: Path = DEFAULT_DIST,
    reuse_venv: bool = False,
    allow_dirty: bool = False,
    allow_unlocked_target: bool = False,
    smoke: bool = True,
    onefile: bool = False,
) -> Path:
    """Create, package, and smoke a release using the declared profile.

    The default is a folder build, zipped for download. ``onefile`` builds the
    single executable instead, which unpacks itself on every start.
    """
    if not allow_dirty and not _is_clean_worktree():
        raise ReleaseBuildError("release builds require a clean Git worktree")

    manifest = json.loads(audit.RELEASE_MANIFEST.read_text(encoding="utf-8"))
    lock_target = audit._matching_lock_target(manifest)
    if lock_target is None and not allow_unlocked_target:
        raise ReleaseBuildError(
            f"no verified lock for Python {sys.version_info.major}.{sys.version_info.minor} on {sys.platform}"
        )

    venv_dir = Path(venv_dir)
    if not reuse_venv and venv_dir.exists():
        shutil.rmtree(venv_dir)
    if not venv_python(venv_dir).exists():
        venv.EnvBuilder(with_pip=True, clear=False).create(venv_dir)
    python = venv_python(venv_dir)

    tools = manifest["build_tools"]
    _run([
        python, "-m", "pip", "install", "--disable-pip-version-check",
        f"pip=={tools['pip']}", f"setuptools=={tools['setuptools']}",
        f"wheel=={tools['wheel']}", f"pyinstaller=={tools['pyinstaller']}",
    ])

    if lock_target is not None:
        requirements = ROOT / "build" / "release-lock-requirements.txt"
        audit.write_locked_requirements(requirements)
        _run([
            python, "-m", "pip", "install", "--disable-pip-version-check",
            "--require-hashes", "--only-binary=:all:", "-r", requirements,
        ])
        _run([python, "-m", "pip", "install", "--no-deps", "--no-build-isolation", "."])
    else:
        _run([python, "-m", "pip", "install", ".[all]"])

    env = os.environ.copy()
    if allow_dirty:
        env["BOP_ALLOW_DIRTY_RELEASE"] = "1"
    if allow_unlocked_target:
        env["BOP_ALLOW_UNLOCKED_RELEASE"] = "1"
    env["BOP_BUILD_MODE"] = "onefile" if onefile else "onedir"
    metadata_dir = ROOT / "build" / "release_metadata"
    _run([python, "scripts/package_contract_audit.py", "--prepare-build-metadata", metadata_dir], env=env)
    _run([
        python, "-m", "PyInstaller", "packaging/bookmark_organizer.spec",
        "--clean", "--noconfirm", "--workpath", work_dir, "--distpath", dist_dir,
    ], env=env)

    artifact = release_executable(Path(dist_dir), onefile=onefile)
    write_license_files(python, artifact.parent)
    if smoke:
        smoke_command: list[str | Path] = [python, "scripts/release_artifact_smoke.py", "--artifact", artifact]
        if allow_dirty:
            smoke_command.append("--allow-dirty")
        _run(smoke_command, env=env)
    if onefile:
        return artifact
    return zip_release_folder(artifact.parent, release_version(python))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venv", type=Path, default=DEFAULT_VENV)
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK)
    parser.add_argument("--dist-dir", type=Path, default=DEFAULT_DIST)
    parser.add_argument("--reuse-venv", action="store_true")
    parser.add_argument("--allow-dirty", action="store_true")
    parser.add_argument("--allow-unlocked-target", action="store_true")
    parser.add_argument("--skip-smoke", action="store_true")
    parser.add_argument(
        "--onefile", action="store_true",
        help="build one self-unpacking executable instead of the zipped folder (slower to start)",
    )
    args = parser.parse_args(argv)
    try:
        artifact = build_release(
            venv_dir=args.venv,
            work_dir=args.work_dir,
            dist_dir=args.dist_dir,
            reuse_venv=args.reuse_venv,
            allow_dirty=args.allow_dirty,
            allow_unlocked_target=args.allow_unlocked_target,
            smoke=not args.skip_smoke,
            onefile=args.onefile,
        )
    except (OSError, ReleaseBuildError, audit.ContractError, subprocess.CalledProcessError) as exc:
        print(f"release build failed: {exc}", file=sys.stderr)
        return 1
    print(artifact)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
