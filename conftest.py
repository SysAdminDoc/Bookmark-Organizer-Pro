"""Process-wide test isolation, established before any application import.

pytest imports the root conftest before it collects a single test module, which
is the only point early enough to matter here. ``constants`` reads
``BOOKMARK_DATA_DIR`` once at import and every module that needs a path binds
the resulting value at ITS import, so a per-class ``setUpClass`` that sets the
variable and reloads ``constants`` cannot redirect anything already imported.
That is not theoretical: on 2026-09-05 the user's real library at
``~/.bookmark_organizer/master_bookmarks.json`` held 141 records, 141 of them
created by this suite, because the CLI and integration cases wrote there
whenever another test module had been imported first.

Setting the variable here, before the first application import, redirects every
consumer including the ones that capture a path at import time, and subprocesses
inherit it through the environment.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest


# Paths the application uses when BOOKMARK_DATA_DIR is unset. Recorded before
# the variable is set so the canary can check them without importing anything.
_REAL_DATA_DIR = Path(os.path.expanduser("~")) / ".bookmark_organizer"
_PROTECTED_PATHS = tuple(
    _REAL_DATA_DIR / name
    for name in (
        "master_bookmarks.json",
        "categories.json",
        "tags.json",
        "ai_config.json",
        "settings.json",
        "api_token.txt",
        "mcp_tokens.json",
        "extension_origins.json",
    )
)


def _install_isolated_data_dir() -> str:
    """Point the application at a throwaway directory for this session."""
    existing = os.environ.get("BOOKMARK_DATA_DIR")
    if existing:
        # An outer harness already isolated us; do not fight it.
        return existing
    session_dir = tempfile.mkdtemp(prefix="bop_test_data_")
    os.environ["BOOKMARK_DATA_DIR"] = session_dir
    atexit.register(_remove_session_dir, session_dir)
    return session_dir


def _remove_session_dir(path: str) -> None:
    """Delete the session folder once the app's log file is closed.

    atexit runs this before logging's own shutdown, which pytest's import of
    logging registered earlier, and Windows won't delete a file a handler still
    has open. Every run used to leave its folder behind with the log in it.
    """
    import logging

    logging.shutdown()
    shutil.rmtree(path, ignore_errors=True)


SESSION_DATA_DIR = _install_isolated_data_dir()


# The API token and the AI keys live in the OS keyring (Windows Credential
# Manager here), which BOOKMARK_DATA_DIR does not redirect. Child processes get
# keyring's always-failing backend through the environment, so they fall back
# to the token file inside the isolated data directory. This process gets a
# backend that keeps everything in a dict for the length of the run.
_CHILD_KEYRING_BACKEND = "keyring.backends.fail.Keyring"
os.environ["PYTHON_KEYRING_BACKEND"] = _CHILD_KEYRING_BACKEND

try:
    import keyring
    from keyring.backend import KeyringBackend
    from keyring.errors import PasswordDeleteError
except ImportError:  # keyring is a runtime dependency, but tests run without it
    keyring = None
else:

    class MemoryKeyring(KeyringBackend):
        """A keyring that lives and dies with the test session."""

        priority = 1

        def __init__(self):
            super().__init__()
            self.passwords: dict[tuple[str, str], str] = {}

        def get_password(self, service, username):
            return self.passwords.get((service, username))

        def set_password(self, service, username, password):
            self.passwords[(service, username)] = password

        def delete_password(self, service, username):
            if self.passwords.pop((service, username), None) is None:
                raise PasswordDeleteError(username)

    keyring.set_keyring(MemoryKeyring())


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown(item, nextitem):
    """Put the session's isolated folder back if a test's teardown unset it.

    A class teardown that pops the variable leaves every later test, and every
    process they start, pointed at the user's real data directory.
    """
    if not os.environ.get("BOOKMARK_DATA_DIR"):
        os.environ["BOOKMARK_DATA_DIR"] = SESSION_DATA_DIR


def _protected_state() -> dict:
    """Fingerprint every protected real path without creating any of them."""
    state = {}
    for path in _PROTECTED_PATHS:
        try:
            state[str(path)] = path.read_bytes() if path.is_file() else None
        except OSError:
            state[str(path)] = None
    return state


@pytest.fixture(scope="session", autouse=True)
def _real_library_is_never_touched():
    """Fail the run if anything wrote to the user's own data directory."""
    before = _protected_state()
    yield
    after = _protected_state()
    changed = sorted(
        path for path, content in after.items() if before.get(path) != content
    )
    assert not changed, (
        "the test suite wrote to the user's real data directory: "
        + ", ".join(changed)
        + "\nA module that captures a path at import time cannot be redirected "
        "by a later setUpClass; isolate through BOOKMARK_DATA_DIR in conftest."
    )
