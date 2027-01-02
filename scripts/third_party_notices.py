"""Write THIRD-PARTY-NOTICES.txt for a release build from the interpreter that built it.

Run it with the release venv's Python, so the installed distributions are the
locked ones that PyInstaller bundled. Each locked package gets an entry with
its license metadata and every license file its wheel carries. CPython's and
Tcl/Tk's licenses come from the base interpreter.
"""

from __future__ import annotations

import argparse
import importlib.metadata as metadata
import re
import sys
import tomllib
import zipfile
from pathlib import Path
from typing import Iterable, Optional

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "pylock.toml"
NOTICES_NAME = "THIRD-PARTY-NOTICES.txt"
_LICENSE_FILE = re.compile(
    r"^(licen[cs]e|copying|notice|authors|copyright|third[-_ ]?party[-_ ]?notices)", re.IGNORECASE
)
_CODE_SUFFIXES = (".py", ".pyc", ".pyi", ".pyd", ".so", ".dll", ".exe")
_RULE = "=" * 78


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", str(name)).lower()


def locked_packages(lock_path: Path = LOCK) -> list[tuple[str, str]]:
    """(name, version) for every locked package with a version; the app itself has none."""
    lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    return sorted(
        (_normalize(item["name"]), str(item["version"]))
        for item in lock.get("packages", []) if item.get("name") and item.get("version")
    )


def entry_header(name: str, version: str) -> str:
    return f"{_RULE}\n{name} {version}\n{_RULE}"


def _license_summary(dist: metadata.Distribution) -> str:
    meta = dist.metadata
    expression = (meta.get("License-Expression") or "").strip()
    if expression:
        return expression
    classifiers = [
        value.split("::")[-1].strip() for value in meta.get_all("Classifier") or []
        if value.startswith("License ::")
    ]
    if classifiers:
        return "; ".join(dict.fromkeys(classifiers))
    text = (meta.get("License") or "").strip()
    first = text.splitlines()[0].strip() if text else ""
    return first if first and len(first) < 120 else ("see the license text below" if text else "not stated")


def _license_texts(dist: metadata.Distribution) -> list[tuple[str, str]]:
    """License and notice files from the wheel's metadata and the top of its own package folder.

    Some wheels keep them only beside the code: onnxruntime ships LICENSE and
    ThirdPartyNotices.txt in ``onnxruntime/`` and nothing in its dist-info.
    """
    texts = []
    seen = set()
    for item in dist.files or []:
        parts = item.parts
        if not parts:
            continue
        in_metadata = parts[0].endswith(".dist-info")
        at_package_top = len(parts) == 2 and not parts[0].endswith((".data", "__pycache__"))
        if not (in_metadata or at_package_top):
            continue
        name = item.name
        if (not _LICENSE_FILE.match(name) or name.upper() == "RECORD"
                or name.lower().endswith(_CODE_SUFFIXES)):
            continue
        try:
            text = Path(dist.locate_file(item)).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        key = " ".join(text.split())
        if text and key not in seen:
            seen.add(key)
            texts.append(("/".join(parts[1:]) if in_metadata else "/".join(parts), text))
    if not texts:
        inline = (dist.metadata.get("License") or "").strip()
        if inline and "\n" in inline:
            texts.append(("License field of the package metadata", inline))
    return texts


def _home(dist: metadata.Distribution) -> str:
    meta = dist.metadata
    for value in meta.get_all("Project-URL") or []:
        label, _, url = value.partition(",")
        if label.strip().lower() in {"source", "repository", "homepage", "home", "source code"}:
            return url.strip()
    return (meta.get("Home-page") or "").strip()


def package_entry(name: str, version: str, dist: Optional[metadata.Distribution]) -> str:
    lines = [entry_header(name, version)]
    if dist is None:
        lines.append("Not installed in the build environment, so no license text was collected.")
        return "\n".join(lines)
    lines.append(f"License: {_license_summary(dist)}")
    home = _home(dist)
    if home:
        lines.append(f"Project: {home}")
    texts = _license_texts(dist)
    if not texts:
        lines.append("The package's wheel ships no license file. The license named above applies.")
    for label, text in texts:
        lines += ["", f"--- {label} ---", text]
    return "\n".join(lines)


def _tcl_tk_licenses(base: Path) -> list[tuple[str, str]]:
    found = []
    for library, folder in (("libtcl", "tcl"), ("libtk", "tk")):
        for archive in sorted((base / "tcl").glob(f"{library}*.zip")):
            with zipfile.ZipFile(archive) as bundle:
                member = next((n for n in bundle.namelist() if n.endswith("license.terms")), None)
                if member:
                    found.append((archive.stem.replace("lib", "", 1),
                                  bundle.read(member).decode("utf-8", "replace").strip()))
        for terms in sorted((base / "tcl").glob(f"{folder}[89]*/license.terms")):
            found.append((terms.parent.name, terms.read_text(encoding="utf-8", errors="replace").strip()))
    return found


def build_notices(packages: Iterable[tuple[str, str]], base: Path = Path(sys.base_prefix)) -> str:
    installed = {_normalize(dist.metadata["Name"]): dist for dist in metadata.distributions()
                 if dist.metadata.get("Name")}
    parts = [
        "Third-party software in Bookmark Organizer Pro",
        "",
        "This release bundles the Python runtime, Tcl/Tk and the packages below.",
        "Each entry gives the license the project declares and the license files",
        "it ships. Bookmark Organizer Pro's own license is in LICENSE.txt.",
        "",
    ]
    cpython = base / "LICENSE.txt"
    version = ".".join(str(part) for part in sys.version_info[:3])
    parts.append(entry_header("CPython", version))
    parts.append(cpython.read_text(encoding="utf-8", errors="replace").strip()
                 if cpython.is_file() else "Python Software Foundation License (LICENSE.txt was not found).")
    tcl = _tcl_tk_licenses(base)
    for label, text in tcl:
        parts += ["", entry_header("Tcl/Tk", label), text]
    if not tcl:
        parts += ["", entry_header("Tcl/Tk", ""), "Tcl/Tk license terms were not found in this Python."]
    for name, locked_version in packages:
        dist = installed.get(name)
        parts += ["", package_entry(name, dist.version if dist else locked_version, dist)]
    return "\n".join(parts) + "\n"


def missing_entries(notices: str, packages: Iterable[tuple[str, str]]) -> list[str]:
    """Locked packages whose exact name and version heading isn't in the notices."""
    return [f"{name} {version}" for name, version in packages
            if f"\n{entry_header(name, version)}\n" not in f"\n{notices}"]


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="where to write the notices file")
    parser.add_argument("--lock", type=Path, default=LOCK)
    args = parser.parse_args(argv)
    packages = locked_packages(args.lock)
    notices = build_notices(packages)
    args.output.write_bytes(notices.encode("utf-8"))
    missing = missing_entries(notices, packages)
    print(f"wrote {args.output} with {len(packages)} packages"
          + (f"; installed versions differ from the lock for {', '.join(missing)}" if missing else ""))
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
