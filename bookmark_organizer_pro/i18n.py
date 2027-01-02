"""Internationalization scaffolding via gettext.

Usage in any module::

    from bookmark_organizer_pro.i18n import _

    label = _("All Links")

At startup the app calls ``setup_locale()`` once. If no translation files
exist the passthrough identity function is used — zero overhead, zero risk.

Translation files live under ``locale/<lang>/LC_MESSAGES/bop.mo``.
Generate the template with::

    python -m bookmark_organizer_pro.i18n

That scans all ``.py`` files for ``_("...")`` calls and writes
``locale/bop.pot``.
"""

from __future__ import annotations

import gettext
import json
import locale
import re
import sys
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from string import Formatter
from typing import Sequence

_SOURCE_LOCALE_DIR = Path(__file__).resolve().parent.parent / "locale"


def locale_roots() -> list[Path]:
    """Every directory a compiled catalog can live in, most specific first.

    A source checkout keeps `locale/` beside the package, but an installed
    wheel and a frozen build do not: PyInstaller unpacks to `_MEIPASS`, Nuitka
    puts data beside the module, and a wheel installs `locale/` inside the
    package. Resolving only the checkout layout meant a catalog could never
    load from anything a user actually installs.
    """
    roots: list[Path] = [Path(__file__).resolve().parent / "locale"]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        roots.append(Path(bundle) / "locale")
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent / "locale")
    roots.append(_SOURCE_LOCALE_DIR)
    seen: set[str] = set()
    unique: list[Path] = []
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def active_locale_dir() -> Path:
    """The first locale root that exists, or the source layout as a fallback."""
    for root in locale_roots():
        if root.is_dir():
            return root
    return _SOURCE_LOCALE_DIR


_LOCALE_DIR = _SOURCE_LOCALE_DIR
_DOMAIN = "bop"
POT_PATH = _LOCALE_DIR / f"{_DOMAIN}.pot"
EXTENSION_DIR = Path(__file__).resolve().parent.parent / "browser-extension"

_translation: gettext.GNUTranslations | gettext.NullTranslations = gettext.NullTranslations()
_active_language = "en"
_PSEUDO_LANGUAGES = {"qps-ploc", "en-xa", "qps-plocm", "ar-xb"}
_RTL_LANGUAGES = {"ar", "dv", "fa", "he", "ku", "ps", "ur", "qps-plocm"}
_PSEUDO_ACCENTS = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "ÅƁÇÐÉƑĜĤÎĴҠĿḾŃÖƤQŔŞŢÛṼŴẊÝŽåƀçðéƒĝĥîĵҡŀḿńöƥqŕşţûṽŵẋýž",
)
_FORMAT_TOKEN = re.compile(r"(\{[^{}]+\}|%\([^)]+\)[#0 +\-]?[0-9.]?[a-zA-Z]|%[sdif])")
_UI_LITERAL_KEYWORDS = {"label", "message", "placeholder", "prompt", "text", "title", "tooltip"}
_MESSAGE_METHODS = {"askokcancel", "askyesno", "showerror", "showinfo", "showwarning"}
# Dataclasses whose string fields end up on screen. Their calls are checked
# like widget calls, so a card built from plain strings can't slip past.
_UI_LITERAL_CALL_KEYWORDS = {
    "ImportSource": {
        "description", "accepted_formats", "privacy_note", "duplicate_policy",
        "import_summary", "next_action", "action_label",
    },
}
_TRANSLATION_CALLS = {
    "_", "N_", "format_message", "format_plural", "ngettext", "pgettext", "npgettext",
}
_STATUS_METHODS = {
    "_set_status", "_show_toast", "_toast", "set_status", "setStatus", "set_counts", "set_text",
}
_EXTENSION_PLACEHOLDER = re.compile(r"\$([A-Za-z][A-Za-z0-9_]*)\$")
_EXTENSION_UI_ASSIGNMENT = re.compile(
    r"(?:textContent|innerText|placeholder|\.title)\s*=\s*([\"'`])(.*?)\1\s*;"
)
_EXTENSION_MESSAGE_CALL = re.compile(
    r"extensionMessage\(\s*([\"'])([A-Za-z0-9_@]+)\1\s*,\s*\[([^\]]*)\]"
)
_EXTENSION_DIRECT_MESSAGE_CALL = re.compile(
    r"\b(?:setStatus|setAddStatus|showEmpty|confirm)\(\s*([\"'`])([^\n]*?)\1"
)
_EXTENSION_SHOW_EMPTY_CALL = re.compile(
    r"\bshowEmpty\(\s*[^,\n]+,\s*([\"'`])([^\n]*?)\1"
)
_EXTENSION_ATTRIBUTE_ASSIGNMENT = re.compile(
    r"\bsetAttribute\(\s*([\"'])(?:aria-label|title|placeholder)\1\s*,\s*([\"'`])([^\n]*?)\2"
)


def _(message: str) -> str:
    return _translation.gettext(message)


def N_(message: str) -> str:
    """Mark a deferred string for extraction without translating at import time."""
    return message


def ngettext(singular: str, plural: str, n: int) -> str:
    return _translation.ngettext(singular, plural, n)


def pgettext(context: str, message: str) -> str:
    """Translate *message* with a disambiguating gettext context."""
    translator = getattr(_translation, "pgettext", None)
    if translator is not None:
        return translator(context, message)
    translated = _translation.gettext(f"{context}\x04{message}")
    return translated.split("\x04", 1)[-1]


def npgettext(context: str, singular: str, plural: str, n: int) -> str:
    """Translate a plural message with a disambiguating gettext context."""
    translator = getattr(_translation, "npgettext", None)
    if translator is not None:
        return translator(context, singular, plural, n)
    translated = _translation.ngettext(f"{context}\x04{singular}", f"{context}\x04{plural}", n)
    return translated.split("\x04", 1)[-1]


def format_message(message: str, /, **values) -> str:
    """Translate a named-placeholder template before formatting it."""
    return _(message).format(**values)


def format_plural(singular: str, plural: str, n: int, /, **values) -> str:
    """Select a translated plural form before applying named placeholders."""
    return ngettext(singular, plural, n).format(**values)


@dataclass(frozen=True)
class _DateStyle:
    """How one locale writes a date and a time of day."""

    order: str
    months: tuple[str, ...]
    day_periods: tuple[str, str] | None  # None means a 24-hour clock.


# Used until setup_locale() runs, and whenever the system can't describe its
# own locale in a form these helpers can lay out.
_ENGLISH_DATES = _DateStyle(
    "mdy",
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    ("AM", "PM"),
)
_date_style = _ENGLISH_DATES
_system_collation = False


def _probe_date_style() -> _DateStyle | None:
    """Read the date conventions of the locale that is set right now."""
    probe = datetime(2003, 11, 22, 15, 4, 5)
    numeric = probe.strftime("%x")
    positions = {"y": numeric.find("03"), "m": numeric.find("11"), "d": numeric.find("22")}
    months = tuple(datetime(2003, month, 1).strftime("%b") for month in range(1, 13))
    if min(positions.values()) < 0 or len(set(months)) != 12 or not all(months):
        # Hijri and Buddhist calendars land here: the stored dates are
        # Gregorian, so relabelling them would show a wrong year.
        return None
    periods = (datetime(2003, 1, 1, 9).strftime("%p"), probe.strftime("%p"))
    twenty_four_hour = "15" in probe.strftime("%X") or not all(periods)
    return _DateStyle(
        "".join(sorted(positions, key=positions.__getitem__)),
        months,
        None if twenty_four_hour else periods,
    )


def _read_date_style(names: Sequence[str]) -> _DateStyle:
    """Ask the C library how the first usable locale writes dates.

    The locale is only borrowed. Leaving LC_TIME set would change every
    strftime() in the process, the ones that stamp files included.
    """
    ctype = locale.setlocale(locale.LC_CTYPE)
    clock = locale.setlocale(locale.LC_TIME)
    try:
        for name in names:
            try:
                # LC_CTYPE has to match or non-ASCII month names decode as noise.
                locale.setlocale(locale.LC_CTYPE, name)
                locale.setlocale(locale.LC_TIME, name)
                style = _probe_date_style()
            except (locale.Error, UnicodeError):
                continue
            if style is not None:
                return style
    finally:
        locale.setlocale(locale.LC_TIME, clock)
        try:
            locale.setlocale(locale.LC_CTYPE, ctype)
        except locale.Error:
            # Windows can report a name it won't take back, such as one with
            # an accent. An empty name is what Python itself starts with.
            locale.setlocale(locale.LC_CTYPE, "")
    return _ENGLISH_DATES


def _use_system_collation(names: Sequence[str]) -> bool:
    """Turn on the system's sort order when it has a usable one."""
    for name in names:
        try:
            locale.setlocale(locale.LC_COLLATE, name)
            # The C locale, and macOS for most languages, compare code points.
            # That puts "b" after "C", which is worse than the built-in key.
            if (
                locale.strxfrm("b") < locale.strxfrm("C")
                and locale.strxfrm("\u00e9tude") < locale.strxfrm("Zebra")
            ):
                return True
        except (locale.Error, OSError):
            continue
    return False


def collation_key(value: object) -> tuple[str, str, str]:
    """Return the one key every list of names in the app sorts by.

    With a usable system locale this is its own order, so Swedish keeps its
    accented letters after z. The fallback ignores case and accents first, then
    puts the plain spelling before the accented one and lower case before upper.
    """
    text = unicodedata.normalize("NFKC", str(value)).replace("\0", "")
    if _system_collation:
        return (locale.strxfrm(text), "", "")
    folded = base = text.casefold()
    if not folded.isascii():
        folded = unicodedata.normalize("NFD", folded)
        base = "".join(character for character in folded if not unicodedata.combining(character))
    return (base, folded, text.swapcase())


def format_date(value: date) -> str:
    """Format a date with a short month name, in the locale's own order."""
    if _date_style.order == "ymd":
        return f"{value.year:04d}-{value.month:02d}-{value.day:02d}"
    return {
        "mdy": "{month} {day}, {year}",
        "dmy": "{day} {month} {year}",
    }.get(_date_style.order, "{month} {day}, {year}").format(
        month=_date_style.months[value.month - 1], day=value.day, year=value.year,
    )


def format_month_day(value: date) -> str:
    """Format a date without its year."""
    if _date_style.order == "ymd":
        return f"{value.month:02d}-{value.day:02d}"
    month = _date_style.months[value.month - 1]
    return f"{value.day} {month}" if _date_style.order == "dmy" else f"{month} {value.day}"


def format_datetime(value: datetime, *, separator: str = " ", seconds: bool = False) -> str:
    """Format a date and a time of day on the locale's 12 or 24-hour clock."""
    tail = f":{value.minute:02d}" + (f":{value.second:02d}" if seconds else "")
    if _date_style.day_periods is None:
        clock = f"{value.hour:02d}{tail}"
    else:
        clock = f"{value.hour % 12 or 12}{tail} {_date_style.day_periods[value.hour >= 12]}"
    return f"{format_date(value)}{separator}{clock}"


def pseudo_localize(message: str, *, rtl: bool = False) -> str:
    """Expand a message while preserving interpolation tokens for layout QA."""
    parts = _FORMAT_TOKEN.split(message)
    transformed = "".join(
        part if _FORMAT_TOKEN.fullmatch(part) else part.translate(_PSEUDO_ACCENTS)
        for part in parts
    )
    padding = "~" * max(2, len(message) // 3)
    rendered = f"⟦{transformed} {padding}⟧"
    return f"\u202b{rendered}\u202c" if rtl else rendered


class PseudoTranslations(gettext.NullTranslations):
    def __init__(self, *, rtl: bool = False):
        super().__init__()
        self.rtl = rtl

    def gettext(self, message: str) -> str:
        return pseudo_localize(message, rtl=self.rtl)

    def ngettext(self, singular: str, plural: str, n: int) -> str:
        return self.gettext(singular if n == 1 else plural)

    def pgettext(self, _context: str, message: str) -> str:
        return self.gettext(message)

    def npgettext(self, _context: str, singular: str, plural: str, n: int) -> str:
        return self.ngettext(singular, plural, n)


def active_language() -> str:
    return _active_language


def is_rtl(lang: str | None = None) -> bool:
    code = (lang or _active_language).replace("_", "-").lower()
    return code in _RTL_LANGUAGES or code.split("-", 1)[0] in _RTL_LANGUAGES


def layout_side(side: str, lang: str | None = None) -> str:
    """Mirror Tk pack sides for RTL locales."""
    if not is_rtl(lang):
        return side
    return {"left": "right", "right": "left"}.get(str(side).lower(), side)


def layout_anchor(anchor: str, lang: str | None = None) -> str:
    """Mirror cardinal Tk anchors for RTL locales."""
    if not is_rtl(lang):
        return anchor
    return {"w": "e", "e": "w", "nw": "ne", "ne": "nw", "sw": "se", "se": "sw"}.get(
        str(anchor).lower(), anchor,
    )


def _system_language() -> str:
    """Return the language the user reads, as a tag like ``de_DE``."""
    if sys.platform == "win32":
        import ctypes

        # getlocale() gives a display name here, such as "Arabic_Saudi Arabia",
        # which matches no catalog and no right-to-left check.
        tag = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage())
        if tag:
            return tag
    return locale.getlocale()[0] or "en"


def setup_locale(lang: str = ""):
    """Initialize translations for *lang* (or the system default).

    Call once at app startup. Safe to call multiple times — later calls
    replace the active translation.
    """
    global _active_language, _translation, _date_style, _system_collation
    if lang:
        tag = locale.normalize(lang.replace("-", "_")).split(".", 1)[0]
        names = [f"{tag}.UTF-8", lang]
    else:
        # The dates and sort order follow the user's own region, which can
        # differ from the language they read.
        lang = _system_language()
        names = [""]

    normalized = lang.replace("_", "-").lower()
    _active_language = normalized
    _date_style, _system_collation = _ENGLISH_DATES, False
    if normalized not in _PSEUDO_LANGUAGES:
        _date_style = _read_date_style(names)
        _system_collation = _use_system_collation(names)
    if normalized in {"qps-ploc", "en-xa"}:
        _translation = PseudoTranslations()
        return
    if normalized in {"qps-plocm", "ar-xb"}:
        _translation = PseudoTranslations(rtl=True)
        return

    for root in locale_roots():
        if not root.is_dir():
            continue
        try:
            candidate = gettext.translation(
                _DOMAIN, localedir=str(root), languages=[lang],
                fallback=True,
            )
        except Exception:
            continue
        # fallback=True hands back NullTranslations when this root has no
        # catalog for the language, so keep looking rather than stopping at
        # the first directory that merely exists.
        if isinstance(candidate, gettext.GNUTranslations):
            _translation = candidate
            return

    _translation = gettext.NullTranslations()


def _escape_pot(message: str) -> str:
    return message.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _call_name(node) -> str:
    import ast

    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _ui_literal_expressions(call):
    """Yield high-confidence user-facing expressions from a UI call."""
    import ast

    extra = _UI_LITERAL_CALL_KEYWORDS.get(_call_name(call.func), ())
    for keyword in call.keywords:
        if keyword.arg in _UI_LITERAL_KEYWORDS or keyword.arg in extra:
            yield keyword.arg, keyword.value
    method = call.func.attr if isinstance(call.func, ast.Attribute) else ""
    if method == "title":
        for argument in call.args[:1]:
            yield "title", argument
    elif method in _MESSAGE_METHODS:
        for index, argument in enumerate(call.args[:2]):
            yield "title" if index == 0 else "message", argument
    elif (
        method == "insert"
        and len(call.args) >= 2
        and isinstance(call.args[0], ast.Constant)
        and call.args[0].value != ""
        and isinstance(call.args[1], ast.Constant)
    ):
        yield "text", call.args[1]


def _untranslated_expressions(expression):
    """Yield literal UI expressions not protected by a translation call."""
    import ast

    if isinstance(expression, ast.Call) and _call_name(expression.func) in _TRANSLATION_CALLS:
        return
    if isinstance(expression, ast.Constant):
        value = expression.value
        if isinstance(value, str) and value.strip():
            compact = value.strip()
            if len(compact) != 1 or not compact.isupper():
                yield expression
        return
    if isinstance(expression, ast.JoinedStr):
        literal_parts = [
            part.value for part in expression.values
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        ]
        if any(part.strip() and any(character.isalpha() for character in part) for part in literal_parts):
            yield expression
        return
    if isinstance(expression, ast.IfExp):
        yield from _untranslated_expressions(expression.body)
        yield from _untranslated_expressions(expression.orelse)
    elif isinstance(expression, ast.BinOp) and isinstance(expression.op, ast.Add):
        yield from _untranslated_expressions(expression.left)
        yield from _untranslated_expressions(expression.right)


_SOURCE_CALLS: dict[tuple[str, bytes], object] = {}


def _source_calls(src_root: Path):
    """Yield ``(path, rel, calls)`` for every module under ``src_root``.

    ``calls`` is every ``ast.Call`` in the file in ``ast.walk`` order, or the
    SyntaxError that stopped the parse. The check runs six collectors over the
    same files, and parsing and walking each file six times made it take over
    a minute on a busy PC. Results are kept per path and content digest, so an
    edited file is read again and an unchanged one is not parsed twice.
    """
    import ast
    import hashlib

    for py_file in sorted(src_root.rglob("*.py")):
        rel = py_file.relative_to(src_root.parent).as_posix()
        raw = py_file.read_bytes()
        key = (rel, hashlib.blake2b(raw, digest_size=16).digest())
        calls = _SOURCE_CALLS.get(key)
        if calls is None:
            try:
                tree = ast.parse(raw.decode("utf-8"), filename=str(rel))
            except SyntaxError as exc:
                calls = exc
            else:
                calls = tuple(node for node in ast.walk(tree) if isinstance(node, ast.Call))
            _SOURCE_CALLS[key] = calls
        yield py_file, rel, calls


def desktop_literal_violations(src_root: Path | None = None) -> list[str]:
    """Return unwrapped high-confidence desktop UI literals."""
    src_root = src_root or Path(__file__).resolve().parent
    violations: list[str] = []
    for py_file, rel, calls in _source_calls(src_root):
        if py_file.resolve() == Path(__file__).resolve():
            continue
        if "/ui/" not in f"/{rel}" and "/app_mixins/" not in f"/{rel}":
            continue
        if isinstance(calls, SyntaxError):
            violations.append(f"{rel}:{calls.lineno or 1}: cannot audit invalid Python")
            continue
        for node in calls:
            for context, expression in _ui_literal_expressions(node):
                for literal in _untranslated_expressions(expression):
                    violations.append(
                        f"{rel}:{literal.lineno}: {context} literal must use _(), "
                        "ngettext(), N_(), or format_message()"
                    )
    return violations


def _format_fields(message: str) -> set[str]:
    fields: set[str] = set()
    try:
        parsed = Formatter().parse(message)
        for _literal, field_name, _format_spec, _conversion in parsed:
            if field_name:
                fields.add(field_name.split(".", 1)[0].split("[", 1)[0])
    except ValueError:
        return {"<invalid>"}
    fields.update(token for token in _FORMAT_TOKEN.findall(message) if token.startswith("%"))
    return fields


def desktop_placeholder_violations(src_root: Path | None = None) -> list[str]:
    """Validate named formatting and plural placeholders in desktop source."""
    import ast

    src_root = src_root or Path(__file__).resolve().parent
    violations: list[str] = []
    for py_file, rel, calls in _source_calls(src_root):
        if py_file.resolve() == Path(__file__).resolve() or isinstance(calls, SyntaxError):
            continue
        for node in calls:
            name = _call_name(node.func)
            if name == "format_message" and node.args:
                template = node.args[0]
                if not isinstance(template, ast.Constant) or not isinstance(template.value, str):
                    violations.append(f"{rel}:{node.lineno}: format_message template must be literal")
                    continue
                expected = _format_fields(template.value)
                actual = {keyword.arg for keyword in node.keywords if keyword.arg}
                if expected != actual:
                    violations.append(
                        f"{rel}:{node.lineno}: format_message placeholders "
                        f"{sorted(expected)} do not match arguments {sorted(actual)}"
                    )
            elif (
                isinstance(node.func, ast.Name)
                and name in {"format_plural", "ngettext", "npgettext"}
                and len(node.args) >= (3 if name == "npgettext" else 2)
            ):
                offset = 1 if name == "npgettext" else 0
                singular, plural = node.args[offset:offset + 2]
                if not all(
                    isinstance(value, ast.Constant) and isinstance(value.value, str)
                    for value in (singular, plural)
                ):
                    violations.append(f"{rel}:{node.lineno}: ngettext forms must be literal")
                    continue
                singular_fields = _format_fields(singular.value)
                plural_fields = _format_fields(plural.value)
                if singular_fields != plural_fields:
                    violations.append(
                        f"{rel}:{node.lineno}: ngettext placeholders differ between forms"
                    )
                elif name in {"format_plural", "npgettext"}:
                    actual = {keyword.arg for keyword in node.keywords if keyword.arg}
                    if singular_fields != actual:
                        violations.append(
                            f"{rel}:{node.lineno}: format_plural placeholders "
                            f"{sorted(singular_fields)} do not match arguments {sorted(actual)}"
                        )
    return violations


def collect_translatable_strings(src_root: Path | None = None) -> dict[str, list[tuple[str, int]]]:
    """Scan literal gettext, deferred, plural, and formatted-message calls."""
    import ast

    src_root = src_root or Path(__file__).resolve().parent
    strings: dict[str, list[tuple[str, int]]] = {}

    for _py_file, rel, calls in _source_calls(src_root):
        if isinstance(calls, SyntaxError):
            continue
        def add(value, line_number: int) -> None:
            if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value.strip():
                strings.setdefault(value.value, []).append((rel, line_number))

        for node in calls:
            if (
                isinstance(node.func, ast.Name)
                and node.func.id in {"_", "N_", "format_message"}
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                add(node.args[0], node.lineno)
            method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
            if method in _STATUS_METHODS and node.args:
                add(node.args[0], node.lineno)
    for locations in strings.values():
        locations.sort()

    return strings


def collect_contextual_strings(
    src_root: Path | None = None,
) -> dict[tuple[str, str], list[tuple[str, int]]]:
    """Collect literal ``pgettext`` messages for contextual POT entries."""
    import ast

    src_root = src_root or Path(__file__).resolve().parent
    strings: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for _py_file, rel, calls in _source_calls(src_root):
        if isinstance(calls, SyntaxError):
            continue
        for node in calls:
            if not (
                isinstance(node.func, ast.Name)
                and node.func.id == "pgettext"
                and len(node.args) >= 2
                and all(
                    isinstance(argument, ast.Constant) and isinstance(argument.value, str)
                    for argument in node.args[:2]
                )
            ):
                continue
            strings.setdefault((node.args[0].value, node.args[1].value), []).append(
                (rel, node.lineno),
            )
    for locations in strings.values():
        locations.sort()
    return strings


def collect_plural_strings(
    src_root: Path | None = None,
) -> dict[tuple[str, str], list[tuple[str, int]]]:
    """Collect literal ngettext and format_plural pairs for POT plural entries."""
    import ast

    src_root = src_root or Path(__file__).resolve().parent
    plurals: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for _py_file, rel, calls in _source_calls(src_root):
        if isinstance(calls, SyntaxError):
            continue
        for node in calls:
            if not (
                isinstance(node.func, ast.Name)
                and node.func.id in {"format_plural", "ngettext"}
                and len(node.args) >= 2
                and all(
                    isinstance(argument, ast.Constant) and isinstance(argument.value, str)
                    for argument in node.args[:2]
                )
            ):
                continue
            pair = (node.args[0].value, node.args[1].value)
            plurals.setdefault(pair, []).append((rel, node.lineno))
    for locations in plurals.values():
        locations.sort()
    return plurals


def collect_contextual_plural_strings(
    src_root: Path | None = None,
) -> dict[tuple[str, str, str], list[tuple[str, int]]]:
    """Collect literal ``npgettext`` pairs for contextual plural POT entries."""
    import ast

    src_root = src_root or Path(__file__).resolve().parent
    plurals: dict[tuple[str, str, str], list[tuple[str, int]]] = {}
    for _py_file, rel, calls in _source_calls(src_root):
        if isinstance(calls, SyntaxError):
            continue
        for node in calls:
            if not (
                isinstance(node.func, ast.Name)
                and node.func.id == "npgettext"
                and len(node.args) >= 3
                and all(
                    isinstance(argument, ast.Constant) and isinstance(argument.value, str)
                    for argument in node.args[:3]
                )
            ):
                continue
            pair = (node.args[0].value, node.args[1].value, node.args[2].value)
            plurals.setdefault(pair, []).append((rel, node.lineno))
    for locations in plurals.values():
        locations.sort()
    return plurals


def build_pot() -> str:
    """Build the gettext template contents from current source strings."""
    strings = collect_translatable_strings()
    plurals = collect_plural_strings()
    contextual_strings = collect_contextual_strings()
    contextual_plurals = collect_contextual_plural_strings()

    lines = [
        '# Bookmark Organizer Pro Translation Template',
        '# This file is auto-generated. Do not edit manually.',
        '#',
        'msgid ""',
        'msgstr ""',
        '"Content-Type: text/plain; charset=UTF-8\\n"',
        '"Content-Transfer-Encoding: 8bit\\n"',
        '',
    ]
    for msg, locations in sorted(strings.items()):
        for rel, line_number in locations:
            lines.append(f"#: {rel}:{line_number}")
        lines.append(f'msgid "{_escape_pot(msg)}"')
        lines.append('msgstr ""')
        lines.append('')
    for (context, msg), locations in sorted(contextual_strings.items()):
        for rel, line_number in locations:
            lines.append(f"#: {rel}:{line_number}")
        lines.append(f'msgctxt "{_escape_pot(context)}"')
        lines.append(f'msgid "{_escape_pot(msg)}"')
        lines.append('msgstr ""')
        lines.append('')
    for (singular, plural), locations in sorted(plurals.items()):
        for rel, line_number in locations:
            lines.append(f"#: {rel}:{line_number}")
        if _format_fields(singular):
            lines.append("#, python-brace-format")
        lines.append(f'msgid "{_escape_pot(singular)}"')
        lines.append(f'msgid_plural "{_escape_pot(plural)}"')
        lines.append('msgstr[0] ""')
        lines.append('msgstr[1] ""')
        lines.append('')
    for (context, singular, plural), locations in sorted(contextual_plurals.items()):
        for rel, line_number in locations:
            lines.append(f"#: {rel}:{line_number}")
        if _format_fields(singular):
            lines.append("#, python-brace-format")
        lines.append(f'msgctxt "{_escape_pot(context)}"')
        lines.append(f'msgid "{_escape_pot(singular)}"')
        lines.append(f'msgid_plural "{_escape_pot(plural)}"')
        lines.append('msgstr[0] ""')
        lines.append('msgstr[1] ""')
        lines.append('')

    return "\n".join(lines)


def write_pot(pot_path: Path | None = None) -> int:
    """Write ``locale/bop.pot`` and return the number of translatable strings."""
    strings = collect_translatable_strings()
    plurals = collect_plural_strings()
    pot_path = pot_path or POT_PATH

    pot_path.parent.mkdir(parents=True, exist_ok=True)
    pot_path.write_text(build_pot(), encoding="utf-8")
    return len(strings) + len(plurals)


def pot_is_current(pot_path: Path | None = None) -> bool:
    """Return whether the committed template matches current source strings."""
    pot_path = pot_path or POT_PATH
    if not pot_path.exists():
        return False
    return pot_path.read_text(encoding="utf-8") == build_pot()


def extension_message_keys(extension_dir: Path | None = None) -> set[str]:
    """Collect manifest and HTML chrome.i18n keys used by extension documents."""
    extension_dir = extension_dir or EXTENSION_DIR
    keys: set[str] = set()
    for manifest_path in (extension_dir / "manifest.json", extension_dir / "manifest.firefox.json"):
        if manifest_path.exists():
            manifest = manifest_path.read_text(encoding="utf-8")
            keys.update(re.findall(r"__MSG_([A-Za-z0-9_@]+)__", manifest))
    attribute = re.compile(
        r"data-i18n(?:-placeholder|-title|-aria-label)?=[\"']([A-Za-z0-9_@]+)[\"']"
    )
    for html_file in sorted(extension_dir.glob("*.html")):
        keys.update(attribute.findall(html_file.read_text(encoding="utf-8")))
    for js_file in sorted(extension_dir.glob("*.js")):
        source = js_file.read_text(encoding="utf-8")
        keys.update(re.findall(r"extensionMessage\(\s*[\"']([A-Za-z0-9_@]+)[\"']", source))
    return keys


def extension_missing_keys(extension_dir: Path | None = None, locale_name: str = "en") -> set[str]:
    extension_dir = extension_dir or EXTENSION_DIR
    catalog_path = extension_dir / "_locales" / locale_name / "messages.json"
    try:
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return extension_message_keys(extension_dir)
    available = {
        str(key) for key, value in catalog.items()
        if isinstance(value, dict) and isinstance(value.get("message"), str) and value["message"]
    }
    return extension_message_keys(extension_dir) - available


class _ExtensionHTMLAudit(HTMLParser):
    """Check that visible extension HTML copy routes through data-i18n."""

    _ATTRIBUTES = {
        "aria-label": "data-i18n-aria-label",
        "placeholder": "data-i18n-placeholder",
        "title": "data-i18n-title",
    }

    def __init__(self, rel: str):
        super().__init__()
        self.rel = rel
        self.stack: list[tuple[str, dict[str, str | None]]] = []
        self.violations: list[str] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.stack.append((tag, attributes))
        for attribute, marker in self._ATTRIBUTES.items():
            value = attributes.get(attribute) or ""
            if value.strip() and marker not in attributes:
                self.violations.append(
                    f"{self.rel}:{self.getpos()[0]}: {attribute} literal requires {marker}"
                )

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        text = " ".join(data.split())
        if not text or not any(character.isalpha() for character in text) or not self.stack:
            return
        tag, attributes = self.stack[-1]
        if tag in {"script", "style"} or (len(text) == 1 and text.isupper()):
            return
        if tag == "title":
            root_attributes = self.stack[0][1] if self.stack else {}
            if "data-i18n-title" not in root_attributes:
                self.violations.append(
                    f"{self.rel}:{self.getpos()[0]}: visible HTML title requires data-i18n-title"
                )
            return
        if "data-i18n" not in attributes:
            self.violations.append(
                f"{self.rel}:{self.getpos()[0]}: visible HTML literal requires data-i18n"
            )


def extension_locale_violations(
    extension_dir: Path | None = None, locale_name: str = "en",
) -> list[str]:
    """Validate extension key coverage, placeholders, and literal UI sinks."""
    extension_dir = extension_dir or EXTENSION_DIR
    violations: list[str] = []
    catalog_path = extension_dir / "_locales" / locale_name / "messages.json"
    try:
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return [f"{catalog_path.as_posix()}:1: invalid extension locale catalog: {exc}"]

    required_substitutions: dict[str, int] = {}
    for key in sorted(extension_message_keys(extension_dir) - set(catalog)):
        violations.append(f"browser-extension:1: locale is missing key {key}")
    for key, value in sorted(catalog.items()):
        if not isinstance(value, dict) or not isinstance(value.get("message"), str) or not value["message"]:
            violations.append(f"{catalog_path.as_posix()}:1: {key} must have a non-empty message")
            continue
        tokens = {token.upper() for token in _EXTENSION_PLACEHOLDER.findall(value["message"])}
        placeholders = value.get("placeholders", {})
        if not isinstance(placeholders, dict):
            violations.append(f"{catalog_path.as_posix()}:1: {key} placeholders must be an object")
            continue
        declared = {str(name).upper() for name in placeholders}
        if tokens != declared:
            violations.append(
                f"{catalog_path.as_posix()}:1: {key} message placeholders "
                f"{sorted(tokens)} do not match declarations {sorted(declared)}"
            )
        for name, definition in placeholders.items():
            content = definition.get("content") if isinstance(definition, dict) else None
            if not isinstance(content, str) or not re.fullmatch(r"\$[1-9][0-9]*", content):
                violations.append(
                    f"{catalog_path.as_posix()}:1: {key}.{name} needs positional content such as $1"
                )
            else:
                required_substitutions[key] = max(
                    required_substitutions.get(key, 0), int(content[1:]),
                )

    for html_file in sorted(extension_dir.glob("*.html")):
        rel = html_file.relative_to(extension_dir.parent).as_posix()
        audit = _ExtensionHTMLAudit(rel)
        audit.feed(html_file.read_text(encoding="utf-8"))
        violations.extend(audit.violations)

    for js_file in sorted(extension_dir.glob("*.js")):
        rel = js_file.relative_to(extension_dir.parent).as_posix()
        source = js_file.read_text(encoding="utf-8")
        for match in _EXTENSION_MESSAGE_CALL.finditer(source):
            arguments = match.group(3).strip()
            provided = 0 if not arguments else arguments.count(",") + 1
            required = required_substitutions.get(match.group(2), 0)
            if provided < required:
                line_number = source.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{rel}:{line_number}: {match.group(2)} needs {required} substitutions, "
                    f"got {provided}"
                )
        for line_number, line in enumerate(source.splitlines(), 1):
            for match in _EXTENSION_UI_ASSIGNMENT.finditer(line):
                visible = re.sub(r"\$\{[^}]+\}", "", match.group(2))
                if len(visible) == 1 and visible.isupper():
                    continue
                if any(character.isalpha() for character in visible):
                    violations.append(
                        f"{rel}:{line_number}: extension UI assignment must use extensionMessage()"
                    )
        for match in _EXTENSION_DIRECT_MESSAGE_CALL.finditer(source):
            visible = re.sub(r"\$\{[^}]+\}", "", match.group(2))
            if any(character.isalpha() for character in visible):
                line_number = source.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{rel}:{line_number}: visible message call must use extensionMessage()"
                )
        for match in _EXTENSION_SHOW_EMPTY_CALL.finditer(source):
            visible = re.sub(r"\$\{[^}]+\}", "", match.group(2))
            if any(character.isalpha() for character in visible):
                line_number = source.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{rel}:{line_number}: visible empty-state message must use extensionMessage()"
                )
        for match in _EXTENSION_ATTRIBUTE_ASSIGNMENT.finditer(source):
            visible = re.sub(r"\$\{[^}]+\}", "", match.group(3))
            if any(character.isalpha() for character in visible):
                line_number = source.count("\n", 0, match.start()) + 1
                violations.append(
                    f"{rel}:{line_number}: visible attribute must use extensionMessage()"
                )
    return violations


def localization_contract_violations() -> list[str]:
    """Return every deterministic localization contract violation."""
    return [
        *desktop_literal_violations(),
        *desktop_placeholder_violations(),
        *extension_locale_violations(),
    ]


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Generate or validate the Bookmark Organizer Pro gettext template.")
    parser.add_argument("--check", action="store_true", help="fail if locale/bop.pot is stale")
    args = parser.parse_args(argv)

    pot_path = POT_PATH
    if args.check:
        current = pot_is_current(pot_path)
        violations = localization_contract_violations()
        if current and not violations:
            print(f"{pot_path} is current")
            return 0
        for violation in violations:
            print(violation, file=sys.stderr)
        if not current:
            print(
                f"{pot_path} is stale; run `python -m bookmark_organizer_pro.i18n` and commit the result.",
                file=sys.stderr,
            )
        return 1

    count = write_pot(pot_path)
    print(f"Wrote {count} translatable strings to {pot_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
