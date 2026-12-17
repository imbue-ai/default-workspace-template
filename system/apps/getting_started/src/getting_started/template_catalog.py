"""The template catalog behind the Getting Started page's "Start from a template" section.

The catalog is a JSON document at a fixed URL (``catalog/new-tab-templates.json`` in the
template repository, by default), fetched on demand and reused for a few hours. The last
copy that parsed is written under the app's state directory, so a machine that cannot
reach the URL keeps showing what it last saw; with no copy at all the page says the
templates failed to load. The document is cross-version data -- an older workspace reads a
newer catalog -- so every model ignores unknown fields, and only the format number and the
four fields a card cannot do without are required.

Beside its templates a catalog may list published apps (``apps``), and a shelf names one as
``app:<name>`` among its template slugs. Both are additions an older reader passes over: it
never reads ``apps``, and its page drops a shelf entry that is no template's slug.
"""

import json
import threading
import time
from abc import ABC
from abc import abstractmethod
from enum import auto
from pathlib import Path
from typing import Any
from typing import Final
from typing import TypeVar
from urllib.parse import urljoin

import httpx
from loguru import logger
from pydantic import ConfigDict
from pydantic import Field
from pydantic import PrivateAttr
from pydantic import ValidationError

from getting_started.errors import StateFileError
from getting_started.errors import TemplateCatalogFormatError
from getting_started.state_files import read_json_object
from getting_started.state_files import write_json_atomic
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure

# The one document format this reader understands; a catalog naming another is refused.
_CATALOG_FORMAT: Final[int] = 1

# The last good copy, under the app's state directory.
CATALOG_CACHE_FILENAME: Final[str] = "template_catalog.json"

# A fetched copy is reused this long before the next request refetches it.
_FRESH_FOR_SECONDS: Final[float] = 6 * 60 * 60.0
# After a failed fetch, requests keep answering what is held for this long before trying again.
_RETRY_AFTER_FAILURE_SECONDS: Final[float] = 60.0
_FETCH_TIMEOUT_SECONDS: Final[float] = 10.0
_FETCH_SLOW_SECONDS: Final[float] = 3.0


_EntryT = TypeVar("_EntryT", bound=FrozenModel)


class RequiredAccount(FrozenModel):
    """A latchkey scope and the permission on it a template needs connected before it runs."""

    model_config = ConfigDict(extra="ignore")

    scope: str = Field(description="The latchkey scope, e.g. slack-api")
    permission: str = Field(description="The permission on that scope, e.g. slack-read-all")


class TemplateChoice(FrozenModel):
    """A decision the template's author left to whoever adopts it."""

    model_config = ConfigDict(extra="ignore")

    summary: str = Field(description="What is unresolved in the published version")
    resolution: str = Field(description="What to do about it")


class CatalogTemplate(FrozenModel):
    """One published template as the catalog lists it."""

    model_config = ConfigDict(extra="ignore")

    slug: str = Field(min_length=1, description="Unique within the catalog; what a shelf refers to")
    title: str = Field(min_length=1, description="The name a card shows")
    description: str = Field(description="One or two sentences")
    repository_url: str = Field(min_length=1, description="The repository an agent adopts it from")
    what_it_is: str = Field(default="", description="Several paragraphs, blank-line separated")
    author: str = Field(default="", description="Who published it; empty when unknown")
    thumbnail: str = Field(
        default="", description="The drawing, relative to the catalog file or absolute; empty for none"
    )
    version: str = Field(default="", description="The published version, e.g. v1; empty when never tagged")
    updated_at: str = Field(default="", description="When the repository last changed, ISO 8601")
    required_accounts: tuple[RequiredAccount, ...] = Field(default=(), description="Accounts to connect")
    required_secrets: tuple[str, ...] = Field(default=(), description="Keys the adopter supplies")
    needs_ai: bool = Field(default=False, description="Whether its code calls a model")
    apt_packages: tuple[str, ...] = Field(default=(), description="System packages it installs")
    choices: tuple[TemplateChoice, ...] = Field(default=(), description="Decisions left to the adopter")


class CatalogApp(FrozenModel):
    """One published app as the catalog lists it, read from the app's ``app.toml``."""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, description="The app's name, unique among the catalog's apps")
    title: str = Field(min_length=1, description="The name a card shows")
    repository_url: str = Field(min_length=1, description="The published repository an agent installs it from")
    description: str = Field(default="", description="One or two sentences")
    author: str = Field(default="", description="Who published it; empty when unknown")
    icon: str = Field(
        default="", description="The app's icon, relative to the catalog file or absolute; empty for none"
    )
    version: str = Field(default="", description="The published semantic version; empty when never published")
    required_accounts: tuple[RequiredAccount, ...] = Field(default=(), description="Permissions it asks for")
    required_secrets: tuple[str, ...] = Field(default=(), description="Keys the adopter supplies")
    needs_ai: bool = Field(default=False, description="Whether its code calls a model")
    apt_packages: tuple[str, ...] = Field(default=(), description="System packages it installs")


class CatalogShelf(FrozenModel):
    """A browsing row: a title and the entries it holds, in display order."""

    model_config = ConfigDict(extra="ignore")

    key: str = Field(min_length=1, description="Stable identifier of the row")
    title: str = Field(min_length=1, description="The row's heading")
    slugs: tuple[str, ...] = Field(
        description="The row's entries, in order: a template's slug, or an app's name behind 'app:'"
    )


class TemplateCatalog(FrozenModel):
    """The whole document, validated."""

    model_config = ConfigDict(extra="ignore")

    format: int = Field(description="The document format; only format 1 is read")
    generated_at: str = Field(default="", description="When the catalog was produced, ISO 8601")
    templates: tuple[CatalogTemplate, ...] = Field(description="Every template, in catalog order")
    apps: tuple[CatalogApp, ...] = Field(default=(), description="Every published app, in catalog order")
    shelves: tuple[CatalogShelf, ...] = Field(default=(), description="The browsing rows, in order")


class TemplateCatalogAvailability(UpperCaseStrEnum):
    """What a read of the store can answer with."""

    # No catalog URL is configured: the page shows no templates section at all.
    DISABLED = auto()
    # A copy fetched within the freshness window.
    FRESH = auto()
    # The last good copy (from disk, or a fetch that could not be refreshed).
    STALE = auto()
    # Nothing was ever fetched and nothing is on disk.
    UNAVAILABLE = auto()


class TemplateCatalogReading(FrozenModel):
    """One answer of the store: the catalog when there is one, and how current it is."""

    availability: TemplateCatalogAvailability = Field(description="How the catalog below should be read")
    catalog: TemplateCatalog | None = Field(description="The catalog, None when disabled or unavailable")


def parse_template_catalog(body: bytes, source: str) -> TemplateCatalog:
    """The catalog in ``body``. A template, app, or shelf that does not validate is skipped with a warning;
    a body that is not a format-1 document raises ``TemplateCatalogFormatError``."""
    try:
        parsed = json.loads(body)
    except ValueError as e:
        raise TemplateCatalogFormatError(f"the catalog at {source} is not JSON: {e}") from e
    return template_catalog_from_document(parsed, source)


def template_catalog_from_document(parsed: Any, source: str) -> TemplateCatalog:
    """The catalog in an already-parsed JSON value (a fetched body, or the copy on disk); refuses
    anything but a format-1 object, and skips a template, app, or shelf that does not validate. A document
    with no ``apps`` list (every catalog before apps could be published) lists none."""
    if not isinstance(parsed, dict):
        raise TemplateCatalogFormatError(f"the catalog at {source} is not a JSON object")
    if parsed.get("format") != _CATALOG_FORMAT:
        raise TemplateCatalogFormatError(
            f"the catalog at {source} has format {parsed.get('format')!r}; this workspace reads format {_CATALOG_FORMAT}"
        )
    templates = _validated_entries(parsed.get("templates"), CatalogTemplate, "template", source)
    apps = _validated_entries(parsed.get("apps", []), CatalogApp, "app", source)
    shelves = _validated_entries(parsed.get("shelves", []), CatalogShelf, "shelf", source)
    return TemplateCatalog(
        format=_CATALOG_FORMAT,
        generated_at=str(parsed.get("generated_at", "")),
        templates=tuple(templates),
        apps=tuple(apps),
        shelves=tuple(shelves),
    )


def _validated_entries(raw_entries: Any, model: type[_EntryT], noun: str, source: str) -> list[_EntryT]:
    if not isinstance(raw_entries, list):
        raise TemplateCatalogFormatError(f"the catalog at {source} carries no {noun} list")
    entries: list[_EntryT] = []
    for raw_entry in raw_entries:
        try:
            entries.append(model.model_validate(raw_entry))
        except ValidationError as e:
            logger.warning("Skipped a {} in the catalog at {}: {}", noun, source, e.errors()[0]["msg"])
    return entries


@pure
def resolve_thumbnail_url(catalog_url: str, thumbnail: str) -> str:
    """Where a template's drawing or an app's icon is: the catalog's path for it resolved against the
    catalog's own URL (an absolute URL stays as it is; an empty one stays empty)."""
    if thumbnail == "":
        return ""
    return urljoin(catalog_url, thumbnail)


class TemplateEntry(FrozenModel):
    """One published template as the catalog route answers it: the catalog's listing, its drawing resolved to a URL."""

    slug: str = Field(description="Unique within the catalog; what a shelf refers to")
    title: str = Field(description="The name a card shows")
    description: str = Field(description="One or two sentences")
    repository_url: str = Field(description="The repository an agent adopts it from")
    what_it_is: str = Field(description="Several paragraphs, blank-line separated")
    author: str = Field(description="Who published it; empty when unknown")
    thumbnail_url: str = Field(description="The absolute URL of the drawing; empty for none")
    version: str = Field(description="The published version, e.g. v1; empty when never tagged")
    updated_at: str = Field(description="When the repository last changed, ISO 8601")
    required_accounts: tuple[RequiredAccount, ...] = Field(description="Accounts to connect")
    required_secrets: tuple[str, ...] = Field(description="Keys the adopter supplies")
    needs_ai: bool = Field(description="Whether its code calls a model")
    apt_packages: tuple[str, ...] = Field(description="System packages it installs")
    choices: tuple[TemplateChoice, ...] = Field(description="Decisions left to the adopter")


class AppEntry(FrozenModel):
    """One published app as the catalog route answers it: the catalog's listing, its icon resolved to a URL."""

    name: str = Field(description="The app's name, unique among the catalog's apps; a shelf names it as app:<name>")
    title: str = Field(description="The name a card shows")
    description: str = Field(description="One or two sentences")
    repository_url: str = Field(description="The published repository an agent installs it from")
    author: str = Field(description="Who published it; empty when unknown")
    icon_url: str = Field(description="The absolute URL of the app's icon; empty for none")
    version: str = Field(description="The published semantic version; empty when never published")
    required_accounts: tuple[RequiredAccount, ...] = Field(description="Permissions it asks for")
    required_secrets: tuple[str, ...] = Field(description="Keys the adopter supplies")
    needs_ai: bool = Field(description="Whether its code calls a model")
    apt_packages: tuple[str, ...] = Field(description="System packages it installs")


class CatalogDocument(FrozenModel):
    """The ``catalog`` object the page reads: the templates and apps with their images resolved to URLs, and the
    shelves."""

    generated_at: str = Field(description="When the catalog was produced, ISO 8601; empty when unknown")
    templates: tuple[TemplateEntry, ...] = Field(description="Every template, in catalog order")
    apps: tuple[AppEntry, ...] = Field(description="Every published app, in catalog order")
    shelves: tuple[CatalogShelf, ...] = Field(description="The browsing rows, in order")


@pure
def template_wire(template: CatalogTemplate, catalog_url: str) -> TemplateEntry:
    return TemplateEntry.model_validate(
        {
            **template.model_dump(exclude={"thumbnail"}),
            "thumbnail_url": resolve_thumbnail_url(catalog_url, template.thumbnail),
        }
    )


@pure
def app_wire(app: CatalogApp, catalog_url: str) -> AppEntry:
    return AppEntry.model_validate(
        {
            **app.model_dump(exclude={"icon"}),
            "icon_url": resolve_thumbnail_url(catalog_url, app.icon),
        }
    )


@pure
def catalog_wire(catalog: TemplateCatalog, catalog_url: str) -> CatalogDocument:
    """The catalog as the route answers it."""
    return CatalogDocument(
        generated_at=catalog.generated_at,
        templates=tuple(template_wire(template, catalog_url) for template in catalog.templates),
        apps=tuple(app_wire(app, catalog_url) for app in catalog.apps),
        shelves=catalog.shelves,
    )


class TemplateCatalogFetcherInterface(MutableModel, ABC):
    """Fetches the catalog document's bytes from its URL."""

    @abstractmethod
    def fetch(self, url: str) -> bytes | None:
        """The document at ``url``, or None when it could not be fetched (already logged)."""


class HttpTemplateCatalogFetcher(TemplateCatalogFetcherInterface):
    """The production fetcher: one GET per call, bounded by a hard timeout and a slow-fetch warning."""

    def fetch(self, url: str) -> bytes | None:
        started_at = time.monotonic()
        try:
            response = httpx.get(url, timeout=_FETCH_TIMEOUT_SECONDS, follow_redirects=True)
        except httpx.HTTPError as e:
            logger.warning("Failed to fetch the template catalog from {}: {}", url, e)
            return None
        elapsed = time.monotonic() - started_at
        if elapsed > _FETCH_SLOW_SECONDS:
            logger.warning("Fetched the template catalog from {} slowly, in {:.1f}s", url, elapsed)
        if response.is_error:
            logger.warning("Fetching the template catalog from {} answered {}", url, response.status_code)
            return None
        return response.content


class TemplateCatalogStore(MutableModel):
    """The catalog as this process holds it: a fetched copy reused for a while, backed by the last good
    copy on disk. ``read`` never raises: it answers the freshest thing it has, or that it has nothing."""

    model_config = {"arbitrary_types_allowed": True, "extra": "forbid", "frozen": False}

    catalog_url: str = Field(frozen=True, description="Where the document is fetched from; empty disables the catalog")
    cache_path: Path = Field(frozen=True, description="Where the last good copy is written")
    fetcher: TemplateCatalogFetcherInterface = Field(frozen=True, description="How the document is fetched")
    fresh_for_seconds: float = Field(
        default=_FRESH_FOR_SECONDS, frozen=True, description="How long a fetched copy is reused"
    )
    retry_after_failure_seconds: float = Field(
        default=_RETRY_AFTER_FAILURE_SECONDS, frozen=True, description="How long a failed fetch is not retried"
    )

    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _catalog: TemplateCatalog | None = PrivateAttr(default=None)
    _is_cache_loaded: bool = PrivateAttr(default=False)
    _is_stale: bool = PrivateAttr(default=True)
    _fetched_at: float | None = PrivateAttr(default=None)
    _failed_at: float | None = PrivateAttr(default=None)

    def read(self, is_retry: bool = False) -> TemplateCatalogReading:
        """The freshest catalog held, fetching first when the held copy is due; ``is_retry`` (a person asking again)
        fetches past the hold that follows a failed fetch."""
        if self.catalog_url == "":
            return TemplateCatalogReading(availability=TemplateCatalogAvailability.DISABLED, catalog=None)
        with self._lock:
            if not self._is_cache_loaded:
                self._catalog = self._read_cache_file()
                self._is_cache_loaded = True
            now = time.monotonic()
            if self._should_fetch(now, is_retry):
                self._refresh_locked(now)
            if self._catalog is None:
                return TemplateCatalogReading(availability=TemplateCatalogAvailability.UNAVAILABLE, catalog=None)
            availability = TemplateCatalogAvailability.STALE if self._is_stale else TemplateCatalogAvailability.FRESH
            return TemplateCatalogReading(availability=availability, catalog=self._catalog)

    def _should_fetch(self, now: float, is_retry: bool) -> bool:
        if self._failed_at is not None:
            if is_retry:
                return True
            if now - self._failed_at < self.retry_after_failure_seconds:
                return False
        return self._fetched_at is None or now - self._fetched_at >= self.fresh_for_seconds

    def _refresh_locked(self, now: float) -> None:
        """Fetch and parse the document; on success it replaces what is held (in memory and on disk),
        on failure what is held is kept and marked stale."""
        body = self.fetcher.fetch(self.catalog_url)
        if body is None:
            self._note_failure(now)
            return
        try:
            catalog = parse_template_catalog(body, self.catalog_url)
        except TemplateCatalogFormatError as e:
            logger.warning("Refused the fetched template catalog: {}", e)
            self._note_failure(now)
            return
        self._catalog = catalog
        self._is_stale = False
        self._fetched_at = now
        self._failed_at = None
        self._write_cache_file(catalog)

    def _note_failure(self, now: float) -> None:
        self._failed_at = now
        self._is_stale = True

    def _read_cache_file(self) -> TemplateCatalog | None:
        document = read_json_object(self.cache_path)
        if document is None:
            return None
        try:
            return template_catalog_from_document(document, str(self.cache_path))
        except TemplateCatalogFormatError as e:
            logger.warning("Ignored the cached template catalog: {}", e)
            return None

    def _write_cache_file(self, catalog: TemplateCatalog) -> None:
        # A copy that cannot be written costs the next process its fallback, not this one its answer.
        try:
            write_json_atomic(self.cache_path, catalog.model_dump(mode="json"))
        except StateFileError as e:
            logger.warning("Could not cache the template catalog at {}: {}", self.cache_path, e)


def build_template_catalog_store(
    catalog_url: str, state_directory: Path, fetcher: TemplateCatalogFetcherInterface | None = None
) -> TemplateCatalogStore:
    """The store over the app's state directory, fetching over HTTP unless a fetcher is injected."""
    return TemplateCatalogStore(
        catalog_url=catalog_url,
        cache_path=state_directory / CATALOG_CACHE_FILENAME,
        fetcher=fetcher if fetcher is not None else HttpTemplateCatalogFetcher(),
    )
