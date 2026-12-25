"""Fail-closed atomic persistence for credential-bearing local files."""

from __future__ import annotations

import functools
import os
import subprocess
import tempfile
import threading
from pathlib import Path


RECOVERY_GUIDANCE = (
    "Credential was not published. Use the OS keyring, or restore owner-only "
    "file-permission support and retry."
)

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
def _acl_api():
    """Bind the few Win32 security calls a rewrite needs, or None off Windows."""
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (ImportError, OSError, AttributeError):
        return None
    pointer = ctypes.c_void_p
    get_info = advapi32.GetNamedSecurityInfoW
    get_info.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, pointer, pointer,
        ctypes.POINTER(pointer), pointer, ctypes.POINTER(pointer),
    ]
    get_info.restype = wintypes.DWORD
    set_info = advapi32.SetNamedSecurityInfoW
    set_info.argtypes = [
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, pointer, pointer, pointer, pointer,
    ]
    set_info.restype = wintypes.DWORD
    get_control = advapi32.GetSecurityDescriptorControl
    get_control.argtypes = [pointer, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD)]
    get_control.restype = wintypes.BOOL
    local_free = kernel32.LocalFree
    local_free.argtypes = [pointer]
    local_free.restype = pointer
    return ctypes, wintypes, get_info, set_info, get_control, local_free


def _copy_private_acl(source: Path, target: Path) -> bool:
    """Give ``target`` the protected access list ``source`` has, in process."""
    api = _acl_api()
    if api is None:
        return False
    ctypes, wintypes, get_info, set_info, get_control, local_free = api
    file_object = 1  # SE_FILE_OBJECT
    dacl_information = 0x00000004
    protected_dacl_information = 0x80000000
    dacl_protected = 0x1000  # SE_DACL_PROTECTED
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    if get_info(
        str(source), file_object, dacl_information, None, None,
        ctypes.byref(dacl), None, ctypes.byref(descriptor),
    ) != 0:
        return False
    try:
        control = wintypes.WORD()
        revision = wintypes.DWORD()
        if (
            not dacl.value
            or not get_control(descriptor, ctypes.byref(control), ctypes.byref(revision))
            or not control.value & dacl_protected
        ):
            return False
        return set_info(
            str(target), file_object, dacl_information | protected_dacl_information,
            None, None, dacl, None,
        ) == 0
    finally:
        local_free(descriptor)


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
    os.replace(temporary, path)
    if _platform_name() == "nt":
        _remember_private(path)


def _restrict_with_icacls(path: Path) -> None:
    username = os.environ.get("USERNAME", "").strip()
    if not username:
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
                f"{username}:(F)",
            ],
            capture_output=True,
            check=False,
            timeout=30,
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
