"""Safe wrappers for common operations with default fallbacks."""

import json
import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from ..logging_config import log


def safe_int(value, default: int = 0) -> int:
    """Safely convert value to int with default fallback."""
    if value is None:
        return default
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def safe_float(value, default: float = 0.0) -> float:
    """Safely convert value to float with default fallback."""
    if value is None:
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def safe_str(value, default: str = "") -> str:
    """Safely convert value to string with default fallback."""
    if value is None:
        return default
    try:
        return str(value)
    except Exception:
        return default


def safe_get(dictionary: dict, key: str, default=None):
    """Safely get value from dictionary with type checking."""
    if dictionary is None or not isinstance(dictionary, dict):
        return default
    return dictionary.get(key, default)


def safe_list_get(lst: list, index: int, default=None):
    """Safely get item from list by index."""
    if lst is None or not isinstance(lst, (list, tuple)):
        return default
    try:
        return lst[index]
    except (IndexError, TypeError):
        return default


def safe_divide(numerator, denominator, default: float = 0.0) -> float:
    """Safely divide with zero-division protection."""
    try:
        if denominator == 0:
            return default
        return float(numerator) / float(denominator)
    except (ValueError, TypeError, ZeroDivisionError):
        return default


def truncate_string(s: str, max_length: int, suffix: str = "...") -> str:
    """Safely truncate a string to maximum length."""
    if not s or not isinstance(s, str):
        return ""
    try:
        max_length = int(max_length)
    except (TypeError, ValueError):
        return ""
    if max_length <= 0:
        return ""
    if len(s) <= max_length:
        return s
    if len(suffix) >= max_length:
        return suffix[:max_length]
    return s[:max_length - len(suffix)] + suffix


# Names Windows routes to a device instead of a file. The check is on the part
# before the first dot, so "NUL.md" and "con.atom.xml" are devices too, and the
# superscript digits count the same as 1, 2 and 3.
_WINDOWS_DEVICE_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
    + [
        f"{port}{digit}"
        for port in ("COM", "LPT")
        for digit in (*"0123456789", chr(0xB9), chr(0xB2), chr(0xB3))
    ]
)


def windows_safe_stem(stem: str, fallback: str = "bookmark") -> str:
    """Finish a candidate file name so Windows can create it.

    Trailing dots and spaces are dropped (Windows strips them silently, so two
    names that differ only there are the same file), an empty result becomes
    ``fallback``, and a reserved device name gets a leading underscore. The
    result depends only on the input, so a rerun writes the same name.
    """
    name = str(stem or "").strip().rstrip(". ")
    if not name:
        name = fallback
    if name.split(".", 1)[0].rstrip().upper() in _WINDOWS_DEVICE_NAMES:
        name = "_" + name
    return name


def safe_filename_stem(
    value,
    *,
    fallback: str = "bookmark",
    max_length: int = 120,
    allowed: str | None = None,
) -> str:
    """Turn a title into the stem of a generated export file name.

    Every writer that names a file after user content goes through here. With
    ``allowed`` unset, only characters Windows forbids are replaced. With
    ``allowed`` set, anything that is not alphanumeric or listed in it is.
    """
    text = str(value or "")
    if allowed is None:
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)
        stem = re.sub(r"_+", "_", stem).strip("_. ")
    else:
        stem = "".join(c if c.isalnum() or c in allowed else "_" for c in text)
    return windows_safe_stem(stem[:max_length], fallback)


def sanitize_filename(filename: str) -> str:
    """Sanitize a filename by removing invalid characters."""
    if not filename:
        return "unnamed"

    sanitized = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', filename)
    return windows_safe_stem(sanitized.strip(' .')[:255], "unnamed")


def safe_json_loads(json_str: str, default=None):
    """Safely parse JSON string with error handling."""
    if not json_str:
        return default
    try:
        return json.loads(json_str)
    except (json.JSONDecodeError, TypeError, ValueError) as e:
        log.warning(f"JSON parse error: {e}")
        return default


def safe_json_dumps(obj, default: str = "{}") -> str:
    """Safely serialize object to JSON string."""
    try:
        return json.dumps(obj, ensure_ascii=False, default=str)
    except (TypeError, ValueError) as e:
        log.warning(f"JSON serialize error: {e}")
        return default


def safe_get_domain(url: str) -> str:
    """Safely extract domain from URL."""
    if not url or not isinstance(url, str):
        return ""
    try:
        parsed = urlparse(url)
        return (parsed.hostname or "").lower().removeprefix("www.")
    except Exception:
        return ""


def validate_config(config: dict, required_keys: list = None, defaults: dict = None) -> dict:
    """Validate and fill missing config values."""
    if config is None:
        config = {}

    if not isinstance(config, dict):
        log.warning("Config is not a dictionary, using defaults")
        config = {}

    if defaults:
        for key, value in defaults.items():
            if key not in config:
                config[key] = value

    if required_keys:
        for key in required_keys:
            if key not in config:
                log.warning(f"Missing required config key: {key}")

    return config


def safe_invoke_callback(callback, *args, **kwargs):
    """Safely invoke a callback with error handling."""
    if callback is None:
        return None
    try:
        return callback(*args, **kwargs)
    except Exception as e:
        log.warning(f"Callback invocation failed: {e}")
        return None


def clamp(value, min_val, max_val):
    """Clamp a value to a range."""
    try:
        return max(min_val, min(max_val, value))
    except (TypeError, ValueError):
        return min_val


def safe_slice(lst, start: int = 0, end: int = None, default=None):
    """Safely slice a list with bounds checking."""
    if lst is None or not isinstance(lst, (list, tuple)):
        return default if default is not None else []
    try:
        return lst[start:end] if end is not None else lst[start:]
    except Exception:
        return default if default is not None else []


def sanitize_for_prompt(text: str, max_len: int = 2000) -> str:
    """Normalize and bound a short trusted prompt field.

    This helper does not make retrieved or third-party text trustworthy. Page
    content must use ``services.ai_context.build_untrusted_evidence`` so its
    data-only role is structurally explicit and provider output is validated.
    """
    if not text:
        return ""
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(text))
    text = text.replace('</system>', '').replace('<|', '').replace('|>', '')
    return text[:max_len]


#: Bookmark fields naming a local file the app reads back.
ARTIFACT_PATH_FIELDS = (
    "snapshot_path",
    "extracted_text_path",
    "screenshot_path",
    "youtube_transcript_path",
)


def resolve_owned_artifact(value, root=None) -> Optional[Path]:
    """The file an artifact field names, only when it sits in the data folder.

    A record can come from a shared file, so a path in it is followed only to
    an existing file under ``root`` (the data folder unless one is given).
    Anything else, any other file on the PC included, counts as no artifact.
    """
    text = str(value or "").strip()
    if not text:
        return None
    if root is None:
        from bookmark_organizer_pro import constants

        root = constants.DATA_DIR
    try:
        base = Path(root).expanduser().resolve()
        path = Path(text).expanduser().resolve(strict=False)
        if path.is_relative_to(base) and path.is_file():
            return path
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def drop_artifact_paths(bookmark) -> None:
    """Clear the file paths on a record read from an import file.

    They name files on the machine the export came from, or anywhere on this
    one, and never the copies in this library's data folder.
    """
    for field_name in ARTIFACT_PATH_FIELDS:
        if getattr(bookmark, field_name, ""):
            setattr(bookmark, field_name, "")
