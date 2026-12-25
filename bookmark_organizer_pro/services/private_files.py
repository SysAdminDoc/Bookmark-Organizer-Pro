"""Fail-closed atomic persistence for credential-bearing local files."""

from __future__ import annotations

import functools
import os
import subprocess
import tempfile
import threading
import time
import types
from pathlib import Path

from bookmark_organizer_pro.child_process import quiet_child_options


RECOVERY_GUIDANCE = (
    "Credential was not published. Use the OS keyring, or restore owner-only "
    "file-permission support and retry."
)

# Windows "Access is denied" and "file in use by another process". Either one
# from a rename means another process has the file open for a moment.
_SHARING_VIOLATIONS = frozenset({5, 32})
REPLACE_RETRY_SECONDS = 2.0

# Files this process has restricted on Windows, keyed by path, with the
# identity, modified time and size they had then. A file that still matches
# keeps its owner-only access list, so it is not handed to icacls again.
_RESTRICTED: dict[str, tuple[int, int, int]] = {}
_RESTRICTED_LOCK = threading.Lock()


class PrivateFilePermissionError(PermissionError):
    """Raised when owner-only permissions cannot be guaranteed."""


def _platform_name() -> str:
    return os.name


def _memo_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _identity(path: Path) -> tuple[int, int, int] | None:
    try:
        details = path.stat()
    except OSError:
        return None
    return details.st_ino, details.st_mtime_ns, details.st_size


def _known_private(path: Path) -> bool:
    identity = _identity(path)
    with _RESTRICTED_LOCK:
        return identity is not None and _RESTRICTED.get(_memo_key(path)) == identity


def _remember_private(path: Path) -> None:
    identity = _identity(path)
    with _RESTRICTED_LOCK:
        if identity is None:
            _RESTRICTED.pop(_memo_key(path), None)
        else:
            _RESTRICTED[_memo_key(path)] = identity


@functools.lru_cache(maxsize=1)
def _win32():
    """Bind the few Win32 security calls used here, or None off Windows."""
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (ImportError, OSError, AttributeError):
        return None
    pointer = ctypes.c_void_p

    def bind(library, name, restype, *argtypes):
        function = getattr(library, name)
        function.argtypes = list(argtypes)
        function.restype = restype
        return function

    return types.SimpleNamespace(
        ctypes=ctypes,
        wintypes=wintypes,
        get_named_security_info=bind(
            advapi32, "GetNamedSecurityInfoW", wintypes.DWORD,
            wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, pointer, pointer,
            ctypes.POINTER(pointer), pointer, ctypes.POINTER(pointer),
        ),
        set_named_security_info=bind(
            advapi32, "SetNamedSecurityInfoW", wintypes.DWORD,
            wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, pointer, pointer, pointer, pointer,
        ),
        get_descriptor_control=bind(
            advapi32, "GetSecurityDescriptorControl", wintypes.BOOL,
            pointer, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD),
        ),
        open_process_token=bind(
            advapi32, "OpenProcessToken", wintypes.BOOL,
            wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
        ),
        get_token_information=bind(
            advapi32, "GetTokenInformation", wintypes.BOOL,
            wintypes.HANDLE, ctypes.c_int, pointer, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ),
        sid_to_string=bind(
            advapi32, "ConvertSidToStringSidW", wintypes.BOOL,
            pointer, ctypes.POINTER(pointer),
        ),
        current_process=bind(kernel32, "GetCurrentProcess", wintypes.HANDLE),
        close_handle=bind(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE),
        local_free=bind(kernel32, "LocalFree", pointer, pointer),
    )


@functools.lru_cache(maxsize=1)
def _current_user_sid() -> str:
    """Return the string SID of the account running this process, or ''.

    icacls resolves a bare user name through the account database, which can
    fail for Entra ID and domain accounts. A SID needs no lookup.
    """
    api = _win32()
    if api is None:
        return ""
    ctypes, wintypes = api.ctypes, api.wintypes
    token = wintypes.HANDLE()
    if not api.open_process_token(api.current_process(), 0x0008, ctypes.byref(token)):
        return ""
    try:
        token_user = 1  # TokenUser
        needed = wintypes.DWORD()
        api.get_token_information(token, token_user, None, 0, ctypes.byref(needed))
        if not needed.value:
            return ""
        buffer = ctypes.create_string_buffer(needed.value)
        if not api.get_token_information(
            token, token_user, buffer, needed, ctypes.byref(needed),
        ):
            return ""
        # TOKEN_USER starts with the SID pointer of its SID_AND_ATTRIBUTES.
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        text = ctypes.c_void_p()
        if not sid or not api.sid_to_string(sid, ctypes.byref(text)):
            return ""
        try:
            return ctypes.wstring_at(text.value)
        finally:
            api.local_free(text)
    finally:
        api.close_handle(token)


def _copy_private_acl(source: Path, target: Path) -> bool:
    """Give ``target`` the protected access list ``source`` has, in process."""
    api = _win32()
    if api is None:
        return False
    ctypes, wintypes = api.ctypes, api.wintypes
    file_object = 1  # SE_FILE_OBJECT
    dacl_information = 0x00000004
    protected_dacl_information = 0x80000000
    dacl_protected = 0x1000  # SE_DACL_PROTECTED
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    if api.get_named_security_info(
        str(source), file_object, dacl_information, None, None,
        ctypes.byref(dacl), None, ctypes.byref(descriptor),
    ) != 0:
        return False
    try:
        control = wintypes.WORD()
        revision = wintypes.DWORD()
        if (
            not dacl.value
            or not api.get_descriptor_control(
                descriptor, ctypes.byref(control), ctypes.byref(revision),
            )
            or not control.value & dacl_protected
        ):
            return False
        return api.set_named_security_info(
            str(target), file_object, dacl_information | protected_dacl_information,
            None, None, dacl, None,
        ) == 0
    finally:
        api.local_free(descriptor)


def restrict_private_file(path: str | Path) -> None:
    """Require owner-only access for an existing file or raise."""

    path = Path(path)
    if _platform_name() != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError as exc:
            raise PrivateFilePermissionError(f"Could not restrict {path.name}. {RECOVERY_GUIDANCE}") from exc
        return
    if _known_private(path):
        return
    _restrict_with_icacls(path)
    _remember_private(path)


def publish_private_file(temporary: str | Path, path: str | Path) -> None:
    """Move a finished temporary file over ``path`` with owner-only access.

    On Windows a destination this process already restricted lends its access
    list to the replacement, so a rewrite starts no icacls process. Anything
    else, or a copy that fails, goes through icacls before it is published.
    """

    temporary = Path(temporary)
    path = Path(path)
    if _platform_name() != "nt":
        restrict_private_file(temporary)
    elif not (_known_private(path) and _copy_private_acl(path, temporary)):
        _restrict_with_icacls(temporary)
    replace_with_retry(temporary, path)
    if _platform_name() == "nt":
        _remember_private(path)


def replace_with_retry(source: str | Path, destination: str | Path) -> None:
    """``os.replace`` that waits out a brief hold by another process on Windows.

    Windows refuses to swap a file that another process has open without delete
    sharing, which Python's own ``open`` never grants: a reader in the desktop
    app, the CLI or the MCP server, a virus scanner or the search indexer. Such a
    hold lasts milliseconds, so a sharing violation is retried for up to
    ``REPLACE_RETRY_SECONDS`` before the error is raised. Every other error is
    raised at once, and a failed swap leaves the destination as it was.
    """

    deadline = time.monotonic() + REPLACE_RETRY_SECONDS
    delay = 0.005
    while True:
        try:
            os.replace(source, destination)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in _SHARING_VIOLATIONS:
                raise
            if time.monotonic() >= deadline:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 0.1)


def _restrict_with_icacls(path: Path) -> None:
    sid = _current_user_sid()
    trustee = f"*{sid}" if sid else os.environ.get("USERNAME", "").strip()
    if not trustee:
        raise PrivateFilePermissionError(
            f"Windows user identity is unavailable for {path.name}. {RECOVERY_GUIDANCE}"
        )
    try:
        completed = subprocess.run(
            [
                "icacls",
                str(path),
                "/inheritance:r",
                "/grant:r",
                f"{trustee}:(F)",
            ],
            capture_output=True,
            check=False,
            timeout=30,
            **quiet_child_options(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PrivateFilePermissionError(
            f"Windows ACL hardening is unavailable for {path.name}. {RECOVERY_GUIDANCE}"
        ) from exc
    if completed.returncode != 0:
        raise PrivateFilePermissionError(
            f"Windows ACL hardening failed for {path.name}. {RECOVERY_GUIDANCE}"
        )


def atomic_write_private_bytes(path: str | Path, payload: bytes) -> None:
    """Publish bytes only after their temporary file is owner-only and durable."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temporary = Path(temporary_name)
    try:
        if _platform_name() != "nt":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = -1
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        publish_private_file(temporary, path)
        if _platform_name() != "nt":
            parent_descriptor = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(parent_descriptor)
            finally:
                os.close(parent_descriptor)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)


def atomic_write_private_text(path: str | Path, payload: str) -> None:
    atomic_write_private_bytes(path, payload.encode("utf-8"))


def atomic_copy_private_file(source: str | Path, destination: str | Path) -> None:
    atomic_write_private_bytes(destination, Path(source).read_bytes())
