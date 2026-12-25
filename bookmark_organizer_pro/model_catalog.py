"""Known provider models, read from a data file that ships with the app.

``model_catalog.json`` is the one list of model names. Nothing here touches the
network: the file says when it was last checked, and an old one says so in
Assistant Settings instead of passing for current.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from .i18n import _, format_date, format_message
from .logging_config import log

CATALOG_PATH = Path(__file__).with_name("model_catalog.json")
CATALOG_SCHEMA = 1
STATUSES = ("active", "retiring", "retired")
LOCAL_PROVIDER = "ollama"


@dataclass(frozen=True)
class CatalogModel:
    """One model a provider has offered."""

    id: str
    context_tokens: int
    local: bool
    status: str = "active"
    retires_on: date | None = None
    replacement: str = ""
    # Set for reasoning models, which reject a temperature (OpenAI's also
    # reject the older token limit name). The value is the effort the app
    # asks for.
    reasoning_effort: str = ""

    def is_retired(self, today: date | None = None) -> bool:
        """A dated model retires on its date, without waiting for a new catalog."""
        if self.status == "retired":
            return True
        return self.retires_on is not None and self.retires_on <= (today or date.today())


@dataclass(frozen=True)
class ModelCatalog:
    """Every known model, with the day the list was last checked."""

    checked: date | None = None
    stale_after_days: int = 0
    providers: dict[str, tuple[CatalogModel, ...]] = field(default_factory=dict)

    def models(self, provider: str) -> tuple[CatalogModel, ...]:
        return self.providers.get(provider, ())

    def find(self, provider: str, model_id: str) -> CatalogModel | None:
        # Ollama reports an untagged model as "name:latest".
        wanted = model_id.removesuffix(":latest")
        return next((model for model in self.models(provider) if model.id == wanted), None)

    def is_stale(self, today: date | None = None) -> bool:
        if self.checked is None:
            return True
        return ((today or date.today()) - self.checked).days > self.stale_after_days


def parse_catalog(payload: dict) -> ModelCatalog:
    """Build a catalog from its JSON form, raising ``ValueError`` on a bad one."""
    if payload.get("schema") != CATALOG_SCHEMA:
        raise ValueError(f"unsupported model catalog schema: {payload.get('schema')!r}")
    providers = {}
    for provider, entries in payload["providers"].items():
        models = []
        for entry in entries:
            if entry["status"] not in STATUSES or entry["runs"] not in ("local", "provider"):
                raise ValueError(f"bad model catalog entry: {entry['id']}")
            retires_on = entry.get("retires_on")
            models.append(CatalogModel(
                id=entry["id"],
                context_tokens=int(entry["context_tokens"]),
                local=entry["runs"] == "local",
                status=entry["status"],
                retires_on=date.fromisoformat(retires_on) if retires_on else None,
                replacement=entry.get("replacement", ""),
                reasoning_effort=entry.get("reasoning_effort", ""),
            ))
        providers[provider] = tuple(models)
    return ModelCatalog(
        checked=date.fromisoformat(payload["checked"]),
        stale_after_days=int(payload["stale_after_days"]),
        providers=providers,
    )


def load_catalog(path: Path = CATALOG_PATH) -> ModelCatalog:
    """Read the shipped catalog. A missing or damaged file leaves typed names working."""
    try:
        return parse_catalog(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        log.error(f"Could not read the model catalog {path.name}: {exc}")
        return ModelCatalog()


MODEL_CATALOG = load_catalog()


def context_label(tokens: int) -> str:
    """Shorten a token count the way providers write it: 8K, 128K, 1M."""
    if tokens >= 1_000_000:
        return f"{round(tokens / 1_000_000)}M"
    return f"{tokens // 1024 if tokens % 1024 == 0 else tokens // 1000}K"


def is_this_pc(server_url: str) -> bool:
    """True when an Ollama address names this PC (blank, localhost or loopback)."""
    try:
        parts = urlsplit(server_url if "//" in server_url else f"//{server_url}")
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return host in ("", "localhost", "::1", "0.0.0.0") or host.startswith("127.")


def _runs_in_ollama_cloud(model_id: str) -> bool:
    return ":" in model_id and model_id.endswith("cloud")


class ModelChoice:
    """The model picked for one provider: from the list, installed, or typed."""

    def __init__(self, provider: str, provider_name: str, model: str, *,
                 catalog: ModelCatalog = MODEL_CATALOG, today: date | None = None):
        self.catalog = catalog
        self.today = today or date.today()
        self.server_url = ""
        self.set_provider(provider, provider_name, model)

    def set_provider(self, provider: str, provider_name: str, model: str) -> None:
        self.provider = provider
        self.provider_name = provider_name
        self.installed: list[str] = []
        self.model = model
        self._listed = model if self.catalog.find(provider, model) else ""

    def set_installed(self, names: list[str]) -> None:
        """List what the local server already has ahead of the catalog."""
        self.installed = list(names)

    def ids(self) -> list[str]:
        known = [model.id for model in self.catalog.models(self.provider)]
        return list(dict.fromkeys([*self.installed, *known]))

    def labels(self) -> list[str]:
        return [self.label_for(model_id) for model_id in self.ids()]

    def label_for(self, model_id: str) -> str:
        """One picker row: name, context window, where it runs, and if it's gone."""
        entry = self.catalog.find(self.provider, model_id)
        parts = [model_id]
        if entry is not None:
            parts.append(format_message("{size} context", size=context_label(entry.context_tokens)))
        parts.append(self._where(model_id))
        if model_id in self.installed:
            parts.append(_("installed"))
        if entry is not None and entry.is_retired(self.today):
            parts.append(_("retired"))
        elif entry is not None and entry.retires_on is not None:
            parts.append(format_message("retires {date}", date=format_date(entry.retires_on)))
        return " · ".join(parts)

    @property
    def is_listed(self) -> bool:
        return self.model in self.ids()

    @property
    def label(self) -> str:
        """What the picker shows; blank while a typed name is in use."""
        return self.label_for(self.model) if self.is_listed else ""

    @property
    def typed(self) -> str:
        """What the free-text box shows; blank while a listed model is in use."""
        return "" if self.is_listed else self.model

    def pick(self, label: str) -> None:
        """Use the model behind a picker row."""
        for model_id in self.ids():
            if self.label_for(model_id) == label:
                self.model = self._listed = model_id
                return

    def type_name(self, text: str) -> None:
        """Use a typed name. Clearing the box goes back to the last listed model."""
        self.model = text.strip() or self._listed or next(iter(self.ids()), "")

    def _where(self, model_id: str) -> str:
        if self.provider != LOCAL_PROVIDER:
            return _("sends data to provider")
        if is_this_pc(self.server_url) and not _runs_in_ollama_cloud(model_id):
            return _("runs locally")
        return _("sends data to server")

    def _destination(self) -> str:
        if self.provider != LOCAL_PROVIDER:
            return format_message("Sends bookmark data to {provider}.", provider=self.provider_name)
        if _runs_in_ollama_cloud(self.model):
            return _("Ollama runs this model in its cloud, so bookmark data leaves this machine.")
        if not is_this_pc(self.server_url):
            return format_message(
                "Sends bookmark data to the Ollama server at {server}.", server=self.server_url)
        return _("Runs on this machine. Bookmark data stays here.")

    def details(self) -> tuple[str, bool]:
        """Describe the chosen model, and say whether that's a warning."""
        entry = self.catalog.find(self.provider, self.model)
        if entry is None:
            if self.model in self.installed:
                return self._destination(), False
            return " ".join((
                format_message(
                    "{model} isn't in the model list, so it's unverified. "
                    "Use Test Provider to see if it answers.", model=self.model),
                self._destination(),
            )), True
        lines = [
            format_message("Context window: {tokens} tokens.", tokens=f"{entry.context_tokens:,}"),
            self._destination(),
        ]
        warning = ""
        if entry.is_retired(self.today):
            warning = self._retired_text(entry)
        elif entry.retires_on is not None:
            warning = format_message(
                "{provider} stops serving {model} on {date}. Switch to {replacement} before then.",
                provider=self.provider_name, model=entry.id,
                date=format_date(entry.retires_on), replacement=entry.replacement)
        return " ".join([warning, *lines] if warning else lines), bool(warning)

    def _retired_text(self, entry: CatalogModel) -> str:
        if entry.retires_on is None:
            return format_message(
                "{provider} has retired {model}, so requests can fail. Pick {replacement} instead.",
                provider=self.provider_name, model=entry.id, replacement=entry.replacement)
        return format_message(
            "{provider} retired {model} on {date}, so requests can fail. Pick {replacement} instead.",
            provider=self.provider_name, model=entry.id,
            date=format_date(entry.retires_on), replacement=entry.replacement)

    def catalog_age(self) -> tuple[str, bool]:
        """Say when the list was checked, and whether it's too old to trust."""
        if self.catalog.checked is None:
            return _("The model list couldn't be read. Type a model name to use it."), True
        checked = format_date(self.catalog.checked)
        if self.catalog.is_stale(self.today):
            return format_message(
                "Model list last checked {date}, so it may be out of date. "
                "Newer models can be missing and listed ones may have been retired.",
                date=checked), True
        return format_message("Model list checked {date}.", date=checked), False
