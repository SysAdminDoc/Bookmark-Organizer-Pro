# Roadmap: Bookmark Organizer Pro

Actionable incomplete work only. Historical and completed material belongs in `CHANGELOG.md`; blocked work remains in `Roadmap_Blocked.md`.

## Research-Driven Additions

### P2

## Research-Driven Additions (2026-09-04)

### P1

### P2

- [ ] P2: R-198: Rebuild with Nuitka 4.4.4 on Python 3.14 and smoke the result
  Why: Nuitka is the second build path, and it has not been run since the toolchain moved. The PyInstaller half of this item is done: the release pins PyInstaller 6.22.3, and on 2026-12-25 builds on the verified 3.11 lock and on Python 3.14 with Tk 9 both passed the artifact smoke from a normal folder and from a directory junction. The 6.22.3 build is the same size as the 6.21.0 one (309,598,390 against 309,573,454 bytes), and start times were within the noise of a busy PC.
  Evidence: `packaging/release_manifest.json` records Nuitka 4.4.4 under `optional_build_tools` and `pyproject.toml` asks for `Nuitka>=4.4,<5.0`, but no Nuitka build of the app has been made with either. MSVC 14.44 from VS 2022 Build Tools is installed for it.
  Touches: `packaging/nuitka_build.py`, `packaging/release_manifest.json`, `README.md` if the build needs new steps
  Acceptance: `python packaging/nuitka_build.py --mode onefile` on Python 3.14 with Nuitka 4.4.4 produces an app that answers `--version` and passes the `--release-contract` probe, and the `--target smoke` build does the same. Any change the build needs lands with it. If Nuitka 4.4.4 can't build the app, the exact failure goes in `Roadmap_Blocked.md` with a recommendation.
  Complexity: M

### P3

## Research-Driven Additions (2026-12-25)

Line numbers refer to commit `7021596`. Check a line before relying on it.

### P0

### P1

### P2

### P3

