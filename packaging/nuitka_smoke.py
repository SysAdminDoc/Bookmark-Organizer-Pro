"""Small executable entry point for Nuitka compiler smoke tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

APP_NAME = "Bookmark Organizer Pro"
APP_VERSION = "6.16.0"


def _release_contract(args: list[str]) -> int:
    """Answer the same headless probe main.py does, without the desktop UI."""
    from bookmark_organizer_pro.release_contract import build_runtime_contract, write_runtime_contract

    output = None
    if "--release-contract-output" in args:
        index = args.index("--release-contract-output") + 1
        if index >= len(args):
            print("--release-contract-output requires a path")
            return 2
        output = Path(args[index])
    report = write_runtime_contract(output) if output else build_runtime_contract()
    print(json.dumps(report, sort_keys=True))
    return 0 if report.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--release-contract":
        return _release_contract(args[1:])
    if args and args[0] not in ("--version", "-V"):
        print("Usage: BookmarkOrganizerProSmoke --version | --release-contract [--release-contract-output PATH]")
        return 2
    print(f"{APP_NAME} v{APP_VERSION}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
