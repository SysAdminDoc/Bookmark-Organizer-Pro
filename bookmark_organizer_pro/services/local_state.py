"""Diagnostics snapshot and redacted support bundles."""

from __future__ import annotations

import hashlib
import hmac
import json
import platform
import re
import secrets
import sys
import zipfile
from dataclasses import dataclass
from datetime import datetime
from importlib import metadata, util
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import unquote, urlsplit

from bookmark_organizer_pro.constants import (
    APP_NAME,
    APP_VERSION,
    LOG_FILE,
    MASTER_BOOKMARKS_FILE,
    SETTINGS_FILE,
    SUPPORT_BUNDLES_DIR,
)
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.settings_store import active_library_file


_DEPENDENCY_MODULES = {
    "Pillow": ("Pillow", "PIL"),
    "darkdetect": ("darkdetect", "darkdetect"),
    "sv-ttk": ("sv-ttk", "sv_ttk"),
    "FastEmbed": ("fastembed", "fastembed"),
    "LanceDB": ("lancedb", "lancedb"),
    "FastMCP": ("fastmcp", "fastmcp"),
    "OpenAI": ("openai", "openai"),
}

_LOG_LINE_RE = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"
    r"\s+\|\s+(?P<level>DEBUG|INFO|WARNING|ERROR|CRITICAL)"
    r"\s+\|\s+(?P<logger>[A-Za-z0-9_.-]{1,80})\s+\|\s*(?P<message>.*)$",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s<>'\"\])}]+", re.IGNORECASE)
_EXCEPTION_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_.]{0,79}(?:Error|Exception))\b"
)
_SAFE_EXCEPTION_TYPES = {
    "ConnectionError",
    "Exception",
    "FileNotFoundError",
    "HTTPError",
    "IOError",
    "JSONDecodeError",
    "OSError",
    "PermissionError",
    "RuntimeError",
    "TclError",
    "TimeoutError",
    "TypeError",
    "ValueError",
}
_SAFE_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_SUPPORT_FILE_NAMES = (
    "diagnostics.json",
    "diagnostics.txt",
    "recent_log_redacted.txt",
    "crash_reports_redacted.txt",
    "README.txt",
)


def _pseudonym(kind: str, value: str, key: bytes) -> str:
    digest = hmac.new(key, value.encode("utf-8", errors="replace"), hashlib.sha256)
    return f"[{kind}:{digest.hexdigest()[:12]}]"


def _file_metadata(path: Path) -> Dict[str, Any]:
    try:
        stat = path.stat()
        return {
            "exists": True,
            "size_bytes": stat.st_size,
            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        }
    except OSError:
        return {"exists": False, "size_bytes": 0, "modified": ""}


def _dependency_status() -> Dict[str, Dict[str, Any]]:
    status: Dict[str, Dict[str, Any]] = {}
    for label, (distribution, module_name) in _DEPENDENCY_MODULES.items():
        available = util.find_spec(module_name) is not None
        version = ""
        if available:
            try:
                version = metadata.version(distribution)
            except metadata.PackageNotFoundError:
                version = "available"
        status[label] = {"available": available, "version": version}
    return status


def _sanitize_log_line(
    line: str,
    *,
    retain_url_hosts: bool,
    pseudonym_key: bytes,
) -> str:
    """Keep operational log shape while replacing all free-form detail."""
    decoded = unquote(str(line or ""))
    match = _LOG_LINE_RE.match(decoded)
    if match:
        timestamp = match.group("timestamp")
        level = match.group("level").upper()
        if level not in _SAFE_LOG_LEVELS:
            level = "INFO"
        logger_name = (
            "BookmarkOrganizer"
            if match.group("logger") == "BookmarkOrganizer"
            else "application"
        )
        message = match.group("message")
        parts = [
            timestamp,
            level,
            logger_name,
            f"detail={_pseudonym('REDACTED', message, pseudonym_key)}",
        ]
    else:
        marker = "TRACEBACK" if decoded.lstrip().startswith("Traceback") else "DETAIL"
        parts = [
            marker,
            f"detail={_pseudonym('REDACTED', decoded, pseudonym_key)}",
        ]
        message = decoded

    exception_types = sorted(
        name for name in set(_EXCEPTION_RE.findall(message))
        if name in _SAFE_EXCEPTION_TYPES
    )[:3]
    if exception_types:
        parts.append(f"exception_type={','.join(exception_types)}")
    if retain_url_hosts:
        hosts = []
        for raw_url in _URL_RE.findall(message):
            try:
                host = (urlsplit(raw_url).hostname or "").encode("idna").decode("ascii")
            except Exception:
                host = ""
            host = host.lower()
            if host and host not in hosts:
                hosts.append(host)
        if hosts:
            parts.append(f"url_hosts={','.join(hosts[:5])}")
    return " | ".join(parts)


def _recent_log_lines(
    limit: int = 250,
    *,
    retain_url_hosts: bool = False,
    pseudonym_key: bytes | None = None,
) -> List[str]:
    key = pseudonym_key or secrets.token_bytes(32)
    if not LOG_FILE.exists():
        return []
    try:
        raw_lines = LOG_FILE.read_text(
            encoding="utf-8",
            errors="replace",
        ).splitlines()[-max(0, min(int(limit), 1000)):]
        return [
            _sanitize_log_line(
                line,
                retain_url_hosts=retain_url_hosts,
                pseudonym_key=key,
            )
            for line in raw_lines
        ]
    except (OSError, TypeError, ValueError):
        return ["ERROR | detail=[LOG_READ_ERROR]"]


def _allowlisted_job_health(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {"available": False}
    result: Dict[str, Any] = {"available": True}
    integer_keys = (
        "jobs",
        "running",
        "failures",
        "retryable_failures",
        "average_duration_ms",
        "processed_bytes",
        "storage_growth_7d_bytes",
        "ledger_bytes",
    )
    for key in integer_keys:
        try:
            result[key] = max(0, int(raw.get(key, 0)))
        except (TypeError, ValueError):
            result[key] = 0
    try:
        result["failure_rate"] = min(1.0, max(0.0, float(raw.get("failure_rate", 0.0))))
    except (TypeError, ValueError):
        result["failure_rate"] = 0.0
    result["privacy"] = {
        "content_stored": False,
        "urls_stored": False,
        "telemetry": False,
    }
    return result


def build_diagnostics_snapshot(
    *,
    retain_url_hosts: bool = False,
    pseudonym_key: bytes | None = None,
    _recent_log: List[str] | None = None,
) -> Dict[str, Any]:
    """Build a redacted diagnostics snapshot without bookmark contents."""
    key = pseudonym_key or secrets.token_bytes(32)
    recent_log = (
        list(_recent_log)
        if _recent_log is not None
        else _recent_log_lines(
            retain_url_hosts=retain_url_hosts,
            pseudonym_key=key,
        )
    )
    recent_errors = [
        line for line in recent_log
        if any(marker in line.upper() for marker in ("ERROR", "CRITICAL", "TRACEBACK", "EXCEPTION"))
    ][-50:]

    try:
        from bookmark_organizer_pro.services.job_ledger import JobLedger
        job_health = _allowlisted_job_health(JobLedger().health())
    except Exception:
        log.debug("Could not summarize job ledger", exc_info=True)
        job_health = {"available": False}

    try:
        from bookmark_organizer_pro.services.processing_timeline import ProcessingTimelineService

        processing_health = ProcessingTimelineService().diagnostics()
    except Exception:
        log.debug("Could not summarize processing timeline", exc_info=True)
        processing_health = {"available": False}

    try:
        from bookmark_organizer_pro.services.mcp_auth import MCPTokenManager
        credential_health = MCPTokenManager().diagnostics()
    except Exception:
        log.debug("Could not summarize credential inventory", exc_info=True)
        credential_health = {"available": False, "recovery_required": False}

    return {
        "schema": "bookmark-organizer-pro/support-diagnostics",
        "schema_version": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "application": {
            "name": APP_NAME,
            "version": APP_VERSION,
            "python": sys.version.split()[0],
            "platform": f"{platform.system()} {platform.release()}",
            "architecture": platform.machine(),
        },
        "dependencies": _dependency_status(),
        "data_files": {
            "bookmarks": _file_metadata(active_library_file(MASTER_BOOKMARKS_FILE)),
            "settings": _file_metadata(SETTINGS_FILE),
            "log": _file_metadata(LOG_FILE),
        },
        "recent_errors": recent_errors,
        "job_health": job_health,
        "processing_health": processing_health,
        "credential_health": credential_health,
        "privacy": {
            "bookmark_contents_included": False,
            "free_form_log_messages_included": False,
            "secrets_redacted": True,
            "url_hosts_included": bool(retain_url_hosts),
            "recent_log_lines": len(recent_log),
        },
    }


def format_diagnostics(snapshot: Dict[str, Any] | None = None) -> str:
    """Return a clipboard-friendly diagnostics summary."""
    snapshot = snapshot or build_diagnostics_snapshot()
    app = snapshot["application"]
    lines = [
        f"{app['name']} v{app['version']}",
        f"Generated: {snapshot['generated_at']}",
        f"Python: {app['python']}",
        f"Platform: {app['platform']} ({app['architecture']})",
        "",
        "Optional Dependencies:",
    ]
    for name, info in snapshot["dependencies"].items():
        version = f" {info['version']}" if info.get("version") else ""
        lines.append(f"- {name}: {'available' if info['available'] else 'missing'}{version}")

    lines.extend(["", "Data Files:"])
    for name, info in snapshot["data_files"].items():
        state = "present" if info["exists"] else "missing"
        lines.append(f"- {name}: {state}, {info['size_bytes']} bytes, modified {info['modified'] or 'n/a'}")

    lines.append("")
    lines.append(f"Recent Errors: {len(snapshot['recent_errors'])}")
    for line in snapshot["recent_errors"][-8:]:
        lines.append(f"- {line}")
    jobs = snapshot.get("job_health", {})
    if jobs.get("jobs") is not None:
        lines.extend([
            "",
            "Local Job Health:",
            f"- Completed: {jobs['jobs']}",
            f"- Failures: {jobs['failures']} ({jobs['failure_rate']:.1%})",
            f"- Retryable: {jobs['retryable_failures']}",
            f"- Processed storage (7d): {jobs['storage_growth_7d_bytes']} bytes",
        ])
    processing = snapshot.get("processing_health", {})
    if processing.get("available"):
        lines.extend([
            "",
            "Processing Timeline:",
            f"- Job events: {processing.get('job_events', 0)}",
            f"- Snapshot failures: {processing.get('snapshot_failures', 0)}",
            f"- Snapshot versions: {processing.get('snapshot_versions', 0)}",
            f"- Retryable failures: {processing.get('retryable_failures', 0)}",
            "- Reader View: " + ", ".join(
                f"{count} {state}"
                for state, count in processing.get("reader_suitability", {}).items()
            ),
        ])
    credentials = snapshot.get("credential_health", {})
    if credentials.get("credential_count") is not None:
        lines.extend([
            "",
            "Local Credential Health:",
            f"- Active: {credentials['active']}",
            f"- Expired: {credentials['expired']}",
            f"- Revoked: {credentials['revoked']}",
            f"- Successful uses: {credentials['successful_uses']}",
            f"- Denied uses: {credentials['failed_uses']}",
        ])
    lines.append("")
    privacy = snapshot.get("privacy", {})
    host_state = "included by user choice" if privacy.get("url_hosts_included") else "excluded"
    lines.append(
        "Privacy: bookmark contents excluded; free-form log messages excluded; "
        f"secrets redacted; URL hosts {host_state}."
    )
    return "\n".join(lines)


@dataclass(frozen=True)
class SupportBundlePreview:
    """Immutable text payload shown before the exact same files are saved."""

    generated_at: str
    files: Tuple[Tuple[str, str], ...]
    retain_url_hosts: bool = False

    def as_dict(self) -> Dict[str, str]:
        return dict(self.files)

    def render(self) -> str:
        sections = []
        for name, content in self.files:
            sections.append(f"===== {name} =====\n{content}")
        return "\n\n".join(sections)


def _safe_report_name(path: Path) -> str:
    """A crash filename fit to print in a bundle.

    The reader finds these by glob, so the name is as untrusted as the body:
    anything can create a file called crash-<anything>.log in that folder.
    """
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", path.name)
    return stem[:80] if stem else "crash-report"


def _redacted_crash_reports(
    limit: int = 3,
    *,
    retain_url_hosts: bool = False,
    pseudonym_key: bytes | None = None,
) -> str:
    """The newest crash reports, whole and redacted.

    The log is sampled to its last few hundred lines, so a crash that happened
    before a busy stretch rotates out of the bundle exactly when it matters
    most. Crash reports are separate files and are included in full.
    """
    from bookmark_organizer_pro.logging_config import (
        is_crash_header_line,
        latest_crash_reports,
    )

    key = pseudonym_key or secrets.token_bytes(32)
    sections: List[str] = []
    for path in latest_crash_reports(limit, directory=Path(LOG_FILE).parent):
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            sections.append(f"=== {_safe_report_name(path)} ===" + "\n" + "ERROR | detail=[CRASH_READ_ERROR]")
            continue
        # The header is fields the crash writer produced itself (build,
        # interpreter, origin, thread) and holds no user content, so it passes
        # through. It ends at the first blank line; everything after that is a
        # traceback and gets the same treatment as a log line. The block is
        # closed on the first non-header line as well, so an exception message
        # containing a newline cannot pose as a header and slip through.
        lines: List[str] = []
        in_header = True
        for line in raw.splitlines():
            if in_header and is_crash_header_line(line):
                lines.append(line)
                continue
            in_header = False
            lines.append(
                _sanitize_log_line(
                    line, retain_url_hosts=retain_url_hosts, pseudonym_key=key,
                )
            )
        redacted = "\n".join(lines)
        sections.append(f"=== {_safe_report_name(path)} ===" + "\n" + redacted)
    return "\n\n".join(sections)


def build_support_bundle_preview(
    *,
    retain_url_hosts: bool = False,
) -> SupportBundlePreview:
    """Build the complete allowlisted bundle payload without writing a file."""
    pseudonym_key = secrets.token_bytes(32)
    recent_log_lines = _recent_log_lines(
        retain_url_hosts=retain_url_hosts,
        pseudonym_key=pseudonym_key,
    )
    snapshot = build_diagnostics_snapshot(
        retain_url_hosts=retain_url_hosts,
        pseudonym_key=pseudonym_key,
        _recent_log=recent_log_lines,
    )
    recent_log = "\n".join(recent_log_lines)
    readme = (
        "Content-private support bundle.\n\n"
        "This archive contains only allowlisted runtime metadata and keyed event "
        "fingerprints. It excludes bookmark titles/content, free-form log messages, "
        "URL paths/queries/fragments, usernames, local paths, credentials, and "
        "settings values. URL hosts are "
        f"{'included by explicit preview choice' if retain_url_hosts else 'excluded'}.\n"
    )
    files = (
        ("diagnostics.json", json.dumps(snapshot, indent=2, sort_keys=True)),
        ("diagnostics.txt", format_diagnostics(snapshot)),
        (
            "recent_log_redacted.txt",
            recent_log or "No log file was available.",
        ),
        (
            "crash_reports_redacted.txt",
            _redacted_crash_reports(
                retain_url_hosts=retain_url_hosts, pseudonym_key=pseudonym_key,
            ) or "No crash reports were recorded.",
        ),
        ("README.txt", readme),
    )
    if tuple(name for name, _content in files) != _SUPPORT_FILE_NAMES:
        raise RuntimeError("Support bundle file allowlist drifted")
    return SupportBundlePreview(
        generated_at=snapshot["generated_at"],
        files=files,
        retain_url_hosts=bool(retain_url_hosts),
    )


def export_redacted_support_bundle(
    destination: str | Path | None = None,
    *,
    preview: SupportBundlePreview | None = None,
) -> Path:
    """Write the exact content-private files previously exposed by a preview."""
    payload = preview or build_support_bundle_preview()
    names = tuple(name for name, _content in payload.files)
    if names != _SUPPORT_FILE_NAMES:
        raise ValueError("Support bundle preview contains files outside the allowlist")
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if destination is None:
        SUPPORT_BUNDLES_DIR.mkdir(parents=True, exist_ok=True)
        bundle_path = SUPPORT_BUNDLES_DIR / f"support_bundle_{timestamp}.zip"
    else:
        target = Path(destination).expanduser()
        if target.suffix.lower() == ".zip":
            target.parent.mkdir(parents=True, exist_ok=True)
            bundle_path = target
        else:
            target.mkdir(parents=True, exist_ok=True)
            bundle_path = target / f"support_bundle_{timestamp}.zip"

    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, content in payload.files:
            bundle.writestr(name, content)
    return bundle_path
