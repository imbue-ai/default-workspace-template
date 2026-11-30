import re
from collections.abc import Iterable
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from typing import Final
from typing import Self
from urllib.parse import quote

from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema
from pydantic_core import core_schema

from app_manifest.errors import InvalidManifestValueError
from app_manifest.errors import PageTemplateFieldError
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure

# The app-name rule is the registration script's rule (system/scripts/forward_port.py,
# ``validate_service_name``): the name becomes the leading label of the app's origin
# hostname. A drift test in forward_port_test.py keeps the two identical.
APP_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9_]+(?:-[a-z0-9_]+)*$")
MAX_APP_NAME_LENGTH: Final[int] = 32
# ``localhost`` and ``auth`` are origin labels. The rest are the first label of every
# standalone supervisord program with a hyphen in its name (``share-gateway``,
# ``host-backup``, ``env-converge``, ``agent-observer``; ``app``, ``owner`` and ``vm``
# stay reserved from the retired ``app-watcher``, ``owner-exec`` and
# ``vm-exec-register``): an app named after one would claim that program as its
# ``<name>-<role>`` sidecar.
# ``system/test_app_manifests.py`` keeps this set in step with
# ``system/supervisord.conf``. ``github`` is the one it cannot see: ``github-sync`` is
# only written once GitHub sync is enabled.
# ``machine`` is the row of the machine origin, which the workspace's boot writes
# (``forward_port.register_machine_origin``) and the share gateway admits the owner alone to.
RESERVED_APP_NAMES: Final[frozenset[str]] = frozenset(
    {"localhost", "auth", "share", "app", "owner", "vm", "host", "env", "github", "agent", "machine"}
)
RESERVED_APP_NAME_PREFIXES: Final[tuple[str, ...]] = ("host-", "agent-")

MAX_DISPLAY_NAME_LENGTH: Final[int] = 64
MAX_APP_DESCRIPTION_LENGTH: Final[int] = 200

LAUNCH_PATH_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")

# A launch path is a path under the app's origin that the shell opens a window at: rooted
# with one slash (``//`` would read as another host), no query string (the shell appends the
# params as one), and nothing a URL would have to escape: only RFC 3986's path characters
# (alphanumerics, ``-._~``, the sub-delimiters, ``:@``, and ``/``), which ``quote`` leaves as they are.
MAX_LAUNCH_PATH_LENGTH: Final[int] = 2048
_LAUNCH_PATH_FORBIDDEN_CHARACTERS: Final[frozenset[str]] = frozenset({"?", "#"})
_LAUNCH_PATH_SAFE_CHARACTERS: Final[str] = "/-._~!$&'()*+,;=:@"

PRIORITY_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9_]+(?:-[a-z0-9_]+)*$")

ICON_SUFFIX: Final[str] = ".svg"

# A name in a preview table: a port name or a copy key, referenced by placeholder.
PREVIEW_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

# The <file> of data/.secrets/<file>.env, as the chat app's secret card writes it, and a
# POSIX shell identifier for each variable the file sets (what `source` accepts).
SECRET_FILE_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
ENV_VAR_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


# The workspace's naming scheme, as the chat app applies it to chats and the terminal to its
# sessions: a user types a human-readable title, and the true name every path, session, and key
# is built from is a deterministic canonical form of it. Everything that is neither a safe-name
# character nor a space is stripped; spaces survive so each run of them becomes one dash.
_CANONICAL_STRIP_PATTERN: Final[re.Pattern[str]] = re.compile(r"[^a-zA-Z0-9 _-]+")
_CANONICAL_SPACES_PATTERN: Final[re.Pattern[str]] = re.compile(r"\s+")


@pure
def canonical_name_from_title(title: str) -> str:
    """The true-name form of a human-readable title ("My Build" -> "My-Build"); "" when nothing usable remains."""
    stripped = _CANONICAL_STRIP_PATTERN.sub("", title.strip())
    return _CANONICAL_SPACES_PATTERN.sub("-", stripped).strip("-_")


@pure
def is_name_conflict(candidate_title: str, taken_names: Iterable[str]) -> bool:
    """Whether ``candidate_title`` collides with a taken name: canonical forms compared case-insensitively.

    The casefold makes the check stricter than tmux's or mngr's own uniqueness, refusing
    near-duplicates ("build" beside "Build") that would only confuse.
    """
    candidate_key = canonical_name_from_title(candidate_title).casefold()
    return any(canonical_name_from_title(name).casefold() == candidate_key for name in taken_names)


@pure
def describe_app_name_problem(name: str) -> str | None:
    """Return why ``name`` cannot be an app name, or None when it can."""
    if not APP_NAME_PATTERN.fullmatch(name):
        return (
            f"invalid app name {name!r}: names must be lowercase alphanumeric/underscore runs "
            "separated by single hyphens"
        )
    if len(name) > MAX_APP_NAME_LENGTH:
        return f"invalid app name {name!r}: names must be at most {MAX_APP_NAME_LENGTH} characters"
    for prefix in RESERVED_APP_NAME_PREFIXES:
        if name.startswith(prefix):
            return f"invalid app name {name!r}: the {prefix!r} prefix is reserved"
    if name in RESERVED_APP_NAMES:
        return f"invalid app name {name!r}: this name is reserved"
    return None


class AppName(str):
    """The registered name of an app: its origin label prefix, program name, and registry key."""

    def __new__(cls, value: str) -> Self:
        problem = describe_app_name_problem(value)
        if problem is not None:
            raise InvalidManifestValueError(problem)
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


# An app part's name, as a theme selects it: ``data-part="<app>.<part>"`` (the workspace-themes plan, section 7).
APP_PART_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9-]{0,47}$")


class AppPartName(str):
    """The name of an element an app lets themes style, unique within the app."""

    def __new__(cls, value: str) -> Self:
        if APP_PART_NAME_PATTERN.fullmatch(value) is None:
            raise InvalidManifestValueError(
                f"app part name {value!r} must be lowercase letters, digits, and dashes, starting with a letter, "
                "at most 48 characters"
            )
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class DisplayName(str):
    """What users see for an app: non-empty, at most 64 characters."""

    def __new__(cls, value: str) -> Self:
        if not value.strip():
            raise InvalidManifestValueError("display_name must not be empty")
        if len(value) > MAX_DISPLAY_NAME_LENGTH:
            raise InvalidManifestValueError(
                f"display_name must be at most {MAX_DISPLAY_NAME_LENGTH} characters, got {len(value)}"
            )
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class SecretFileName(str):
    """The <file> of a data/.secrets/<file>.env an app runs under: a lowercase slug."""

    def __new__(cls, value: str) -> Self:
        if not SECRET_FILE_NAME_PATTERN.fullmatch(value):
            raise InvalidManifestValueError(
                f"invalid secret file {value!r}: names match ^[a-z0-9][a-z0-9-]{{0,63}}$ (the <file> of data/.secrets/<file>.env)"
            )
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class EnvVarName(str):
    """An environment variable a secret file sets: a POSIX shell identifier."""

    def __new__(cls, value: str) -> Self:
        if not ENV_VAR_NAME_PATTERN.fullmatch(value):
            raise InvalidManifestValueError(
                f"invalid variable name {value!r}: names are letters, digits and underscores, not starting with a digit"
            )
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class LaunchPathId(str):
    """The id of a launch path an app declares: lowercase, starts alphanumeric, at most 32 characters."""

    def __new__(cls, value: str) -> Self:
        if not LAUNCH_PATH_ID_PATTERN.fullmatch(value):
            raise InvalidManifestValueError(
                f"invalid launch path id {value!r}: ids match ^[a-z0-9][a-z0-9-]{{0,31}}$ (lowercase, no leading hyphen)"
            )
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


@pure
def _describe_launch_path_problem(value: str) -> str | None:
    """Return why ``value`` cannot be a launch path, or None when it can."""
    if not value.startswith("/") or value.startswith("//"):
        return f"invalid launch path {value!r}: a launch path starts with a single '/'"
    if len(value) > MAX_LAUNCH_PATH_LENGTH:
        return f"invalid launch path {value!r}: at most {MAX_LAUNCH_PATH_LENGTH} characters"
    if any(character in _LAUNCH_PATH_FORBIDDEN_CHARACTERS for character in value):
        return f"invalid launch path {value!r}: no query string or fragment; the shell appends the params"
    if quote(value, safe=_LAUNCH_PATH_SAFE_CHARACTERS) != value:
        return f"invalid launch path {value!r}: nothing a URL would escape (no whitespace, quotes, or non-ASCII)"
    return None


@pure
def _describe_one_line_problem(value: str, field_name: str, max_length: int) -> str | None:
    """Why ``value`` cannot be one non-empty line of at most ``max_length`` characters, or None when it can."""
    if not value.strip():
        return f"{field_name} must not be empty"
    if "\n" in value or "\r" in value:
        return f"invalid {field_name} {value!r}: a {field_name} is a single line"
    if len(value) > max_length:
        return f"{field_name} must be at most {max_length} characters, got {len(value)}"
    return None


class AppDescription(str):
    """One line saying what an app is for, in the person's terms: non-empty, at most 200 characters."""

    def __new__(cls, value: str) -> Self:
        problem = _describe_one_line_problem(value, "description", MAX_APP_DESCRIPTION_LENGTH)
        if problem is not None:
            raise InvalidManifestValueError(problem)
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class LaunchPathValue(str):
    """A path under an app's origin that a window opens at: rooted, no query string, nothing to escape."""

    def __new__(cls, value: str) -> Self:
        problem = _describe_launch_path_problem(value)
        if problem is not None:
            raise InvalidManifestValueError(problem)
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


# Where a message for one chat is sent (``chat_message_path``; desktop-interface contracts.md section 2): a launch
# path, but for the one segment that stands for the chat.
CHAT_ID_PLACEHOLDER: Final[str] = "{chat_id}"
# What stands in for the placeholder while the rest of the path is held to the launch path rule.
_CHAT_ID_STAND_IN: Final[str] = "chat_id"


class ChatMessagePath(str):
    """A path under an app's origin that takes a message for one chat: a launch path with the placeholder
    ``{chat_id}`` as exactly one of its segments."""

    def __new__(cls, value: str) -> Self:
        if value.split("/").count(CHAT_ID_PLACEHOLDER) != 1 or value.count(CHAT_ID_PLACEHOLDER) != 1:
            raise InvalidManifestValueError(
                f"invalid chat message path {value!r}: exactly one segment is the placeholder {CHAT_ID_PLACEHOLDER!r}"
            )
        problem = _describe_launch_path_problem(value.replace(CHAT_ID_PLACEHOLDER, _CHAT_ID_STAND_IN))
        if problem is not None:
            raise InvalidManifestValueError(
                f"invalid chat message path {value!r}: but for its placeholder it is a launch path, which is rooted, "
                "has no query string or fragment, and holds nothing a URL would escape"
            )
        return super().__new__(cls, value)

    def for_chat(self, chat_id: str) -> str:
        """The path for the chat ``chat_id``, whose id is percent-encoded whole, so it stays the one segment."""
        segment = quote(chat_id, safe="")
        # Whatever sends the request would take a dot segment out of the path, and its neighbour with it.
        if segment in (".", ".."):
            segment = segment.replace(".", "%2E")
        return self.replace(CHAT_ID_PLACEHOLDER, segment)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


# A message type an app may handle (desktop-interface contracts.md section 2): a lowercase prefix, a colon, and a
# lowercase kebab-case name (``minds:focus-chat``, ``open:file``). The type says what the message means, not who
# sends it. ``shell:`` is the app contract's own prefix, whose messages the shell answers itself.
MESSAGE_TYPE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9]*:[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_MESSAGE_TYPE_LENGTH: Final[int] = 64
APP_CONTRACT_MESSAGE_PREFIX: Final[str] = "shell:"


class MessageType(str):
    """The type of a message an app handles: ``<prefix>:<kebab-name>``, at most 64 characters, never ``shell:``."""

    def __new__(cls, value: str) -> Self:
        if not MESSAGE_TYPE_PATTERN.fullmatch(value) or len(value) > MAX_MESSAGE_TYPE_LENGTH:
            raise InvalidManifestValueError(
                f"invalid message type {value!r}: a message type is a lowercase prefix, ':', and a lowercase "
                f"kebab-case name, at most {MAX_MESSAGE_TYPE_LENGTH} characters"
            )
        if value.startswith(APP_CONTRACT_MESSAGE_PREFIX):
            raise InvalidManifestValueError(
                f"invalid message type {value!r}: '{APP_CONTRACT_MESSAGE_PREFIX}' is the app contract's own prefix"
            )
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


# A keybinding action id: the key a person's chosen chords are stored under in the profile files, so it is the
# ``workspace_profile`` library's id rule (``APP_OR_ACTION_ID_RE``), and stable across releases.
KEYBINDING_ACTION_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_KEYBINDING_ACTION_LABEL_LENGTH: Final[int] = 80


class KeybindingActionId(str):
    """The id of a keybinding action an app declares: lowercase, starts alphanumeric, at most 64 characters."""

    def __new__(cls, value: str) -> Self:
        if not KEYBINDING_ACTION_ID_PATTERN.fullmatch(value):
            raise InvalidManifestValueError(
                f"invalid keybinding action id {value!r}: ids match ^[a-z0-9][a-z0-9_-]{{0,63}}$"
            )
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class KeybindingActionLabel(str):
    """What a keybinding action does, as the Keyboard shortcuts dialog shows it: one line, at most 80 characters."""

    def __new__(cls, value: str) -> Self:
        problem = _describe_one_line_problem(value, "keybinding label", MAX_KEYBINDING_ACTION_LABEL_LENGTH)
        if problem is not None:
            raise InvalidManifestValueError(problem)
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


# A page template (a ``show`` message handler's page and each of its ``showing`` pages; desktop-interface
# contracts.md section 2): a path under the app's origin with ``{field}`` placeholders the shell fills from the
# message's fields, optionally ending in a fixed query string. A field's value is itself a rooted path (a file's),
# so a template may start with a placeholder rather than a ``/``.
PAGE_TEMPLATE_PLACEHOLDER_PATTERN: Final[re.Pattern[str]] = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")
_PAGE_TEMPLATE_QUERY_SAFE_CHARACTERS: Final[str] = "/?-._~!$&'()*+,;=:@"
# What a field's value keeps as it is when the shell percent-encodes it, one path segment at a time: the
# characters ``encodeURIComponent`` leaves alone, so a page the shell builds is spelled as a page's own links spell
# it, and the one a window already shows is recognized.
_PAGE_TEMPLATE_FIELD_SAFE_CHARACTERS: Final[str] = "!'()*"


@pure
def _describe_page_template_problem(value: str) -> str | None:
    """Return why ``value`` cannot be a page template, or None when it can."""
    if len(value) > MAX_LAUNCH_PATH_LENGTH:
        return f"invalid page template {value!r}: at most {MAX_LAUNCH_PATH_LENGTH} characters"
    if "#" in value:
        return f"invalid page template {value!r}: no fragment"
    path_part, _, query = value.partition("?")
    if "{" in query or "}" in query or quote(query, safe=_PAGE_TEMPLATE_QUERY_SAFE_CHARACTERS) != query:
        return f"invalid page template {value!r}: the query string is fixed, with nothing a URL would escape"
    literal = PAGE_TEMPLATE_PLACEHOLDER_PATTERN.sub("", path_part)
    if "{" in literal or "}" in literal:
        return f"invalid page template {value!r}: a placeholder is '{{' a field name '}}', such as '{{path}}'"
    if quote(literal, safe=_LAUNCH_PATH_SAFE_CHARACTERS) != literal:
        return f"invalid page template {value!r}: nothing a URL would escape outside the placeholders"
    if PAGE_TEMPLATE_PLACEHOLDER_PATTERN.match(path_part) is None and (
        not path_part.startswith("/") or path_part.startswith("//")
    ):
        return f"invalid page template {value!r}: a page template starts with a single '/' or a placeholder"
    return None


class PageTemplate(str):
    """A page of an app built from a message: a path with ``{field}`` placeholders and an optional fixed query."""

    def __new__(cls, value: str) -> Self:
        problem = _describe_page_template_problem(value)
        if problem is not None:
            raise InvalidManifestValueError(problem)
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


@pure
def _percent_encoded_field_value(value: str) -> str:
    return "/".join(quote(segment, safe=_PAGE_TEMPLATE_FIELD_SAFE_CHARACTERS) for segment in value.split("/"))


@pure
def render_page_template(template: PageTemplate, fields: Mapping[str, Any]) -> str:
    """The page ``template`` names for a message's ``fields``: each placeholder replaced by its field's string value,
    percent-encoded one path segment at a time. A value ending in ``/`` that the template follows with ``/`` joins it
    as one slash, so ``{path}/`` of the root ``/`` is ``/``.

    Raises PageTemplateFieldError when a field is missing or not a string, or when the result is not a rooted path.
    """
    path_part, separator, query = str(template).partition("?")

    def _field_value(match: re.Match[str]) -> str:
        name = match.group(1)
        value = fields.get(name)
        if not isinstance(value, str):
            raise PageTemplateFieldError(f"the message's {name!r} field is missing or not a string")
        encoded = _percent_encoded_field_value(value)
        if encoded.endswith("/") and path_part.startswith("/", match.end()):
            return encoded[:-1]
        return encoded

    page = PAGE_TEMPLATE_PLACEHOLDER_PATTERN.sub(_field_value, path_part) + separator + query
    if not page.startswith("/") or page.startswith("//"):
        raise PageTemplateFieldError(f"the page {page!r} built from {str(template)!r} is not a rooted path")
    return page


class PriorityName(str):
    """A memory-shedding band name: a key of ``oom_priority.bands.SERVICE_BANDS`` (``user`` by default)."""

    def __new__(cls, value: str) -> Self:
        if not PRIORITY_NAME_PATTERN.fullmatch(value):
            raise InvalidManifestValueError(f"invalid priority {value!r}: expected a band name such as 'user'")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class LaunchParamName(NonEmptyStr):
    """The name of a launch path's param or preset, as the manifest declares it and the shell sends it (a GET launch
    path's query, a POST launch path's body)."""


class ProgramName(NonEmptyStr):
    """The supervisord program that runs an app."""

    def __new__(cls, value: str) -> Self:
        if not value or any(character.isspace() for character in value):
            raise InvalidManifestValueError(f"invalid program {value!r}: must be a non-empty name without whitespace")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class PreviewName(str):
    """A name a preview table declares and its placeholders refer to: a port name or a copy key."""

    def __new__(cls, value: str) -> Self:
        if not PREVIEW_NAME_PATTERN.fullmatch(value):
            raise InvalidManifestValueError(f"invalid preview name {value!r}: names match ^[a-z][a-z0-9_-]{{0,31}}$")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class AppUrl(NonEmptyStr):
    """The URL an app is reachable at from inside the workspace, exactly as registered."""


class IconPath(str):
    """The manifest's icon file: a relative ``.svg`` path, resolved against the manifest's directory."""

    def __new__(cls, value: str) -> Self:
        path = Path(value)
        if not value or path.is_absolute():
            raise InvalidManifestValueError(f"invalid icon {value!r}: must be a path relative to the manifest")
        if path.suffix.lower() != ICON_SUFFIX:
            raise InvalidManifestValueError(f"invalid icon {value!r}: must be an {ICON_SUFFIX} file")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


# A reference names one literal artifact, so a path that could match many is refused
# outright rather than expanded: the manifest is a declaration of ownership, and every
# entry has to be checkable against the tree exactly.
_GLOB_CHARACTERS: Final[tuple[str, ...]] = ("*", "?", "[", "]")

# Trees a reference may never name: the vendored subtrees are not this repo's to own,
# and everything under data/ is gitignored runtime state that no review or test pass
# should be pointed at.
_FORBIDDEN_REFERENCE_PREFIXES: Final[tuple[str, ...]] = ("system/vendor/", "data/")

_MAX_REFERENCE_NOTE_LENGTH: Final[int] = 200

# The gitignore prefix that re-includes a path an earlier pattern excluded.
_EXCLUDE_NEGATION_PREFIX: Final[str] = "!"


@pure
def _describe_repo_relative_path_problem(value: str, field_name: str) -> str | None:
    """Why ``value`` cannot be a repo-root-relative POSIX path, or None when it can."""
    if not value or not value.strip():
        return f"{field_name} must not be empty"
    if value.startswith("/"):
        return f"invalid {field_name} {value!r}: must be relative to the repo root, not absolute"
    if "\\" in value:
        return f"invalid {field_name} {value!r}: paths are POSIX, so backslashes are not allowed"
    # One trailing slash only says that the path names a directory. Every other hole -- a
    # '..' or '.' segment, or an empty one -- makes the path something git never reports a
    # changed file as, so nothing beneath it would ever be matched.
    segments = value.removesuffix("/").split("/")
    if ".." in segments:
        return f"invalid {field_name} {value!r}: '..' segments are not allowed"
    if "." in segments:
        return f"invalid {field_name} {value!r}: '.' segments are not allowed"
    if "" in segments:
        return f"invalid {field_name} {value!r}: empty segments are not allowed"
    return None


@pure
def is_path_covered_by(footprint_entry: str, candidate: str) -> bool:
    """Whether ``candidate`` is the footprint entry itself or sits beneath it.

    A trailing slash on the entry only says that it names a directory, so it is ignored.
    """
    entry = footprint_entry.rstrip("/")
    return candidate == entry or candidate.startswith(f"{entry}/")


class RepoRelativePath(str):
    """A POSIX path relative to the repo root, as a creation's footprint names its parts.

    Each subclass narrows the rule by overriding ``_describe_problem``; the validation and
    the error it raises live here once.
    """

    def __new__(cls, value: str) -> Self:
        problem = cls._describe_problem(value)
        if problem is not None:
            raise InvalidManifestValueError(problem)
        return super().__new__(cls, value)

    @classmethod
    def _describe_problem(cls, value: str) -> str | None:
        return _describe_repo_relative_path_problem(value, "path")

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())


class ReferencePath(RepoRelativePath):
    """A literal repo-root-relative file or directory that an app declares it owns."""

    @classmethod
    def _describe_problem(cls, value: str) -> str | None:
        problem = _describe_repo_relative_path_problem(value, "reference path")
        if problem is not None:
            return problem
        if value.endswith("/"):
            return f"invalid reference path {value!r}: name a directory without a trailing slash"
        for character in _GLOB_CHARACTERS:
            if character in value:
                return (
                    f"invalid reference path {value!r}: a reference is a literal path, but this "
                    f"contains the glob character {character!r}"
                )
        for prefix in _FORBIDDEN_REFERENCE_PREFIXES:
            if value.startswith(prefix):
                return f"invalid reference path {value!r}: nothing under {prefix!r} can be referenced"
        return None


class ExcludeGlob(RepoRelativePath):
    """A repo-root-relative gitignore-style glob naming paths a footprint never considers."""

    @classmethod
    def _describe_problem(cls, value: str) -> str | None:
        # The built-in excludes are a denylist rather than a default, so a gitignore
        # negation -- which would re-include whatever an earlier pattern excluded -- is
        # refused instead of being honoured.
        if value.startswith(_EXCLUDE_NEGATION_PREFIX):
            return (
                f"invalid exclude glob {value!r}: a leading {_EXCLUDE_NEGATION_PREFIX!r} would "
                "re-include an excluded path, and the excludes are a denylist"
            )
        return _describe_repo_relative_path_problem(value, "exclude glob")


class ReferenceNote(str):
    """One line saying why a referenced artifact belongs to an app and which surface it uses."""

    def __new__(cls, value: str) -> Self:
        problem = _describe_one_line_problem(value, "reference note", _MAX_REFERENCE_NOTE_LENGTH)
        if problem is not None:
            raise InvalidManifestValueError(problem)
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema())
