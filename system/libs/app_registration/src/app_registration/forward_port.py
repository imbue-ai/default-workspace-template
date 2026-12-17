"""Register or remove an app port in data/.state/apps.toml.

Uses file locking to safely upsert or remove entries. Called by services
on startup to declare the ports they expose: a supervisord program line runs the
``system/scripts/forward_port.py`` stub, and Python code imports this module and
calls ``register_manifest``, ``register`` or ``remove``.

Usage:
    python3 system/scripts/forward_port.py --manifest system/apps/files/app.toml --url http://localhost:8300
    python3 system/scripts/forward_port.py --name terminal --url http://localhost:7681
    python3 system/scripts/forward_port.py --icon-file system/apps/foo/icon.svg --name foo --url http://localhost:8090
    python3 system/scripts/forward_port.py --remove --name terminal

This module is deliberately standard-library only, so it runs under a plain
``python3``: app program lines run it that way before their own command,
including the ones users scaffolded, which no release rewrites. It reads TOML
with ``tomllib`` and writes the registry's flat ``[[apps]]`` shape with the
private writer below.

Manifests
---------
An app with a directory ships ``system/apps/<package>/app.toml`` (see
``system/libs/app_manifest`` for the schema). ``--manifest <path>`` reads it
and copies its static fields onto the row: ``display_name``, ``description``, ``api_schema_path``, ``critical``,
``stop_when_no_windows``, ``uses_microphone``, ``priority``, ``program`` (default: the name), ``internal``, ``system``, ``launcher_rank``,
``default_shortcut`` (one table or an array of them, as ``default_shortcuts``: each one's launch and mode), ``seeds_shortcuts``,
``launch_paths`` (id, label, path, the names of the params, and ``method``, ``presets``, ``text_param``,
``draft_param``, ``mention_param``, and ``app_params`` when given), ``pin`` (path, and style, scope, and
default_mode when given), ``window`` (each of its keys the manifest wrote), ``window_closed_path``, ``suggestion_settings_path``, ``cloud_connections_path``, ``chat_message_path``, ``first_run_provider_step_path``, ``message_handlers`` (type, and path or show with showing and
reload_when_raised), ``keybindings`` (id, label, and default_chords), and ``theming_mode`` (the ``[theming]``
table's mode, when the manifest has one); the icon is read from the file the manifest names, relative to the manifest.
Every manifest field is authoritative on every call, so a re-registration with a changed manifest updates the row.
Only what is copied from files is checked here (the name rule, the icon markup,
the value types); the manifest's other rules are the ``app_manifest`` library's
job, applied by ``validate-manifest`` and by every reader of the registry.
``--name --url`` without a manifest registers rows for things with no app
directory (previews, isolated test servers); ``--display-name`` gives such a
row the label users read, since the raw service name is what the workspace
falls back to.

Icons
-----
An app may register an icon so the workspace UI can draw it instead of a
generic glyph. ``docs/system/app-icons.md`` holds what one must look like (a
216 by 216 two-layer tile, and the palette it is coloured from); this module only
checks that the markup is safe to store.

**The registry stores the SVG markup itself**, as a plain TOML string on the
entry, not a path to a file. A path would have to be readable by
every consumer -- the system-interface server, the desktop client, and anything
reading the registry off a shared host -- at whatever moment it renders, and
those do not share a filesystem view with the service that registered. The
markup travels with the entry through the existing apps.toml -> services
event -> WebSocket path with no extra plumbing and no file access at all.
``--icon-file`` (and the manifest's ``icon``) is only an input convenience: the
file is read once here, at registration time, and its contents (not its path)
are what gets persisted.

The markup is validated before it is stored, because it is eventually inlined
into the workspace DOM: ``validate_icon`` accepts exactly one well-formed
``<svg>`` element with nothing that executes or reaches off the page, capped
at ``MAX_ICON_LENGTH`` (see its docstring). An icon is REQUIRED when a
registration would create a new, non-``--internal`` entry; existing entries
re-register untouched. ``--no-icon`` skips the requirement, keeping the
generic letter monogram -- it does not hide the entry (that is
``--internal``'s job).
"""

import argparse
import contextlib
import fcntl
import logging
import os
import re
import secrets
import tempfile
import tomllib
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any, TypedDict

_logger = logging.getLogger(__name__)

DEFAULT_APPS_FILE = "data/.state/apps.toml"
ENV_APPS_FILE = "MINDS_APPS_FILE"

# Each service's public origin uses an UNGUESSABLE hostname label,
# ``<name>-<rand>`` (e.g. ``terminal-x7k9q2w1``), both locally
# (``<label>.host-<hex>.localhost``) and on a share
# (``<label>.<ws-domain>``). On a share the workspace's frpc claims these
# explicit labels instead of the wildcard, so the relay drops any SNI it was
# not told about -- CT only ever exposes the bare ``*.<ws-domain>`` cert name,
# which no longer routes. The random suffix is the one hostname component CT
# never sees. Minted once per service and persisted (stable across re-share so
# bookmarks/layouts keep working); see blueprint/random-service-labels/.
#
# A label is a strict RFC 1123 hostname label: a name's underscores become
# hyphens. Browsers tolerate an underscore in a hostname, but ``java.net.URI``
# (so every JDK-based HTTP client) refuses to parse it as a host, and Python's
# ``ssl`` will not match a wildcard certificate against it. Labels minted
# before this rule keep their underscore (a label never changes once
# persisted), so readers map a label back to its name through the registry,
# never by transforming the label.
_LABEL_RANDOM_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_LABEL_RANDOM_LENGTH = 8

# Cap the service name so ``<name>-<rand>`` always fits a 63-char DNS label
# (name + 1 hyphen + 8 random chars), with generous headroom.
MAX_SERVICE_NAME_LENGTH = 32

# Cap on a display name, mirroring ``app_manifest.primitives.DisplayName``
# (this script is stdlib-only and cannot import the library). A row whose
# display name breaks that rule fails validation on read and is skipped, which
# hides the app entirely, so the rule is applied here at registration time; a
# drift test in forward_port_test.py keeps the two copies identical.
MAX_DISPLAY_NAME_LENGTH = 64

# Cap on an app's description, mirroring ``app_manifest.primitives.AppDescription``
# (this script is stdlib-only and cannot import the library). The same trap as the
# display name above, and one that has already been fallen into: a description that
# grows past the cap registers here without complaint, then fails validation on read,
# so the shell skips the row and the app stops existing -- no launcher tile, no way to
# open a window -- with only a log line to say why. A drift test in
# forward_port_test.py keeps the two copies identical.
MAX_APP_DESCRIPTION_LENGTH = 200

# Service-name rule: lowercase alphanumeric/underscore runs separated by
# single hyphens (no uppercase, no leading/trailing/consecutive hyphens).
# The registered name seeds the leading label of the service's origin
# hostname: ``mint_service_label`` derives ``<name>-<rand>`` from it, served
# at http://<name>-<rand>.host-<hex>.localhost:8421/ locally (share hostnames
# follow the same prefix rule on a longer base), so the name must work as a
# hostname label. Underscores are tolerated for legacy names --
# ``system_interface`` predates this scheme; ``mint_service_label`` turns
# them into hyphens in the origin label -- but new apps should stick to
# kebab-case (the build-app scaffold enforces the stricter rule; a drift test
# in forward_port_test.py keeps that rule a subset of this one, and keeps the
# app_manifest library's copy of this rule identical).
NAME_PATTERN = re.compile(r"^[a-z0-9_]+(?:-[a-z0-9_]+)*$")

# Workspace hostnames carry their coordinate as a ``host-<hex>`` label (and
# ``agent-`` is the legacy spelling of the same coordinate). A service whose
# name starts with either prefix could collide with the coordinate label when
# hostnames are parsed, so both prefixes are reserved.
RESERVED_NAME_PREFIXES = ("host-", "agent-")

# ``localhost`` is the local origin's root domain; a service by that name
# would produce the nonsense hostname ``localhost.host-<hex>.localhost``.
# ``auth`` is reserved for the share stack's dedicated ``auth-<rand>`` label
# (the sole public ``/_auth/*`` origin), so no app may claim it. The rest are
# the first label of every standalone supervisord program with a hyphen in
# its name: an app named ``share`` would claim ``share-gateway`` as its
# ``share-<role>`` sidecar when its footprint is computed. ``machine`` is the
# machine origin's row (``MACHINE_ORIGIN_NAME`` below).
RESERVED_NAMES = frozenset(
    {
        "localhost",
        "auth",
        "share",
        "app",
        "owner",
        "vm",
        "host",
        "env",
        "github",
        "agent",
        "machine",
    }
)
# The machine origin: the one row that is an origin of the share and no app. It
# names the signed listener of the doorway that serves this workspace, which the
# share gateway admits the workspace's owner alone to. The name is reserved, so
# ``register`` and ``remove`` refuse it and only ``register_machine_origin`` and
# ``remove_machine_origin`` write the row.
MACHINE_ORIGIN_NAME = "machine"

# Cap on the stored SVG markup. Generous for a hand-drawn or exported glyph
# (icons in this repo run from a few hundred bytes to a couple of kilobytes)
# while keeping apps.toml small:
# every consumer re-reads the whole registry on every change, and the markup
# is broadcast to every connected client.
MAX_ICON_LENGTH = 16384

# The SVG namespace, as ElementTree spells it in a parsed tag.
_SVG_NAMESPACE = "http://www.w3.org/2000/svg"

# Elements that must not appear in stored markup, because inlining them would
# run code (``script``), leak rules into the host document (``style``), or
# embed arbitrary HTML (``foreignObject``).
_FORBIDDEN_ICON_ELEMENTS = frozenset({"script", "style", "foreignobject"})

# Attributes that name a resource. Only same-document references (``#id``) are
# allowed, so an icon can never fetch, track, or embed anything remote.
_ICON_REFERENCE_ATTRIBUTES = frozenset({"href", "src"})

# Control characters have no business in markup and would have to be escaped to
# survive a TOML round trip; tab/newline/carriage return are ordinary
# whitespace in XML and are kept.
_ALLOWED_CONTROL_CHARACTERS = frozenset({"\t", "\n", "\r"})

# The manifest keys copied verbatim onto the row, with the type each must have.
# ``name`` (validated separately), ``icon`` (read from the named file), and the
# structured keys (``default_shortcut``, ``launch_paths``, ``pin``, ``window``,
# ``message_handlers``, ``keybindings``) are handled on their own. ``program`` defaults to the
# name when the manifest omits it.
_MANIFEST_STRING_KEYS = (
    "display_name",
    "description",
    "api_schema_path",
    "priority",
    "program",
    "window_closed_path",
    "suggestion_settings_path",
    "cloud_connections_path",
    "chat_message_path",
    "first_run_provider_step_path",
)
_MANIFEST_BOOL_KEYS = (
    "critical",
    "internal",
    "system",
    "stop_when_no_windows",
    "uses_microphone",
    "seeds_shortcuts",
)
_MANIFEST_INT_KEYS = ("launcher_rank",)
# A per-entry copier for one manifest array of tables: ``(copied, None)`` or ``(None, error)``.
_TableCopier = Callable[[Any, Path], tuple[dict[str, object] | None, str | None]]

# The registry keys a manifest owns. A manifest registration rewrites every one
# of them (absent in the manifest means absent on the row), so a stale value
# from an earlier manifest never lingers. ``instances``, ``instances_url``, and
# ``actions`` are keys no manifest declares any more (the tabbed shell's), and
# ``default_shortcut`` is the one table ``default_shortcuts`` replaced; they stay
# here so a registration clears them off a row an older release wrote.
# CLEANUP: drop the three tabbed-shell keys around late October 2026, once
# every workspace has re-registered its apps under the release that retired
# them, and ``default_shortcut`` once no registry row predates the
# ``default_shortcuts`` key; every app rewrites its row when it next starts.
_MANIFEST_OWNED_KEYS = (
    "display_name",
    "description",
    "api_schema_path",
    "instances",
    "instances_url",
    "critical",
    "stop_when_no_windows",
    "uses_microphone",
    "priority",
    "program",
    "internal",
    "system",
    "launcher_rank",
    "default_shortcut",
    "default_shortcuts",
    "seeds_shortcuts",
    "actions",
    "launch_paths",
    "pin",
    "window",
    "window_closed_path",
    "suggestion_settings_path",
    "cloud_connections_path",
    "chat_message_path",
    "first_run_provider_step_path",
    "message_handlers",
    "keybindings",
    "theming_mode",
)

# The optional keys of a manifest's ``[pin]`` table, each a string when present; ``path`` is
# required. The row carries only what the manifest wrote, and the reader fills the defaults.
_PIN_OPTIONAL_STRING_KEYS = ("style", "scope", "default_mode")
# The keys of a manifest's ``[window]`` table, each optional, with the type each must have and how an error names it.
# The row carries only what the manifest wrote, and the reader fills the defaults.
_WINDOW_KEY_TYPES: tuple[tuple[str, type, str], ...] = (
    ("title_bar", str, "a string"),
    ("can_maximize", bool, "a boolean"),
    ("fits_content_height", bool, "a boolean"),
    ("opens_at", str, "a string"),
    ("open_width", int, "an integer"),
    ("open_height", int, "an integer"),
)
# The optional string keys of a launch path entry, copied when the manifest wrote them; the reader fills the defaults.
_LAUNCH_PATH_OPTIONAL_STRING_KEYS = (
    "method",
    "text_param",
    "draft_param",
    "mention_param",
)

# The TOML basic-string escapes for the characters that have a short form;
# every other control character is written as ``\uXXXX``.
_TOML_SHORT_ESCAPES = {
    "\\": "\\\\",
    '"': '\\"',
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}


class RegistryError(Exception):
    """Base error for the registry this script maintains."""


class UnsupportedRegistryValueError(RegistryError, TypeError):
    """A value the registry's flat ``[[apps]]`` shape cannot hold."""


class MalformedRegistryError(RegistryError, ValueError):
    """A registry file whose top-level shape is not ``[[apps]]`` tables."""


class RegistrationError(RegistryError):
    """A registration or removal the registry refuses; the message says why."""


def _local_name(tag: str) -> str:
    """Strip ElementTree's ``{namespace}`` prefix from a tag or attribute name."""
    if tag.startswith("{"):
        return tag.rpartition("}")[2]
    return tag


def _validate_icon_element(element: ElementTree.Element) -> str | None:
    """Return an error message when ``element`` or any descendant is unsafe to inline."""
    for node in element.iter():
        if not isinstance(node.tag, str):
            # A comment or processing instruction survived the raw-markup
            # check; treat it the same way.
            return "invalid icon: comments and processing instructions are not allowed"
        tag = _local_name(node.tag).lower()
        if tag in _FORBIDDEN_ICON_ELEMENTS:
            return f"invalid icon: <{tag}> elements are not allowed"
        for attribute_name, attribute_value in node.attrib.items():
            name = _local_name(attribute_name).lower()
            if name.startswith("on"):
                return f"invalid icon: event-handler attribute {name!r} is not allowed"
            if "javascript:" in attribute_value.lower().replace(" ", ""):
                return f"invalid icon: attribute {name!r} contains a javascript: URL"
            if name in _ICON_REFERENCE_ATTRIBUTES and not attribute_value.startswith(
                "#"
            ):
                return (
                    f"invalid icon: attribute {name!r} must reference the icon "
                    "itself (a '#id' fragment); icons may not point at external "
                    "or data: resources"
                )
    return None


def validate_icon(icon: str) -> str | None:
    """Return an error message when ``icon`` cannot be stored as an app icon.

    Returns None for usable markup. The markup is stored verbatim and later
    inlined into the workspace DOM, so this is the only gate: it accepts
    exactly one well-formed ``<svg>`` element containing nothing that executes
    (``<script>``, ``on*`` handlers, ``javascript:`` URLs), nothing that styles
    the host document (``<style>``), nothing that embeds foreign content
    (``<foreignObject>``), and no reference to anything outside the icon
    itself. Prologue syntax (``<?xml ...?>``, ``<!DOCTYPE ...>``, comments,
    CDATA) is rejected outright rather than tolerated, so what is stored is a
    single element and nothing else.
    """
    markup = icon.strip()
    if not markup:
        return "invalid icon: the icon is empty"
    if len(markup) > MAX_ICON_LENGTH:
        return (
            f"invalid icon: the markup is {len(markup)} characters, over the "
            f"{MAX_ICON_LENGTH}-character limit"
        )
    for character in markup:
        if character < " " and character not in _ALLOWED_CONTROL_CHARACTERS:
            return "invalid icon: the markup contains control characters"
    if "<?" in markup or "<!" in markup:
        return (
            "invalid icon: the markup must be a bare <svg> element with no XML "
            "declaration, doctype, comments, or CDATA"
        )
    try:
        root = ElementTree.fromstring(markup)
    except ElementTree.ParseError as error:
        return f"invalid icon: the markup is not well-formed XML ({error})"
    root_tag = root.tag if isinstance(root.tag, str) else ""
    if root_tag not in ("svg", f"{{{_SVG_NAMESPACE}}}svg"):
        return (
            f"invalid icon: the root element is <{_local_name(root_tag) or '?'}>, "
            "but an icon must be a single <svg> element"
        )
    return _validate_icon_element(root)


def read_icon_file(path: Path) -> tuple[str | None, str | None]:
    """Read and validate icon markup from ``path``, returning ``(markup, error_message)``.

    Only one of the two is ever set. The file's *contents* (validated,
    stripped) are what gets persisted; the path is not recorded anywhere.
    """
    if path.suffix.lower() != ".svg":
        return (
            None,
            f"icon file {str(path)!r} must be an .svg file (icons are SVG-only so every glyph stays in the same vector style)",
        )
    if not path.is_file():
        return None, f"icon file {str(path)!r} does not exist"
    try:
        markup = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return None, f"icon file {str(path)!r} could not be read as UTF-8 text: {error}"
    icon_error = validate_icon(markup)
    if icon_error is not None:
        return None, icon_error
    return markup.strip(), None


def mint_service_label(name: str) -> str:
    """Mint an unguessable ``<name>-<rand>`` origin label for a freshly-registered service.

    The name's underscores become hyphens so the label is a valid hostname
    label everywhere (``system_interface`` -> ``system-interface-<rand>``).
    """
    suffix = "".join(
        secrets.choice(_LABEL_RANDOM_ALPHABET) for _ in range(_LABEL_RANDOM_LENGTH)
    )
    return f"{name.replace('_', '-')}-{suffix}"


def validate_display_name(value: str) -> str | None:
    """Return an error message when ``value`` cannot be a row's display name."""
    if not value.strip():
        return "display_name must not be empty"
    if len(value) > MAX_DISPLAY_NAME_LENGTH:
        return f"display_name must be at most {MAX_DISPLAY_NAME_LENGTH} characters, got {len(value)}"
    return None


def validate_description(value: str) -> str | None:
    """Return an error message when ``value`` cannot be a row's description."""
    if not value.strip():
        return "description must not be empty"
    if "\n" in value or "\r" in value:
        return "description must be a single line"
    if len(value) > MAX_APP_DESCRIPTION_LENGTH:
        return (
            f"description must be at most {MAX_APP_DESCRIPTION_LENGTH} characters, "
            f"got {len(value)}"
        )
    return None


def validate_service_name(name: str) -> str | None:
    """Return an error message when ``name`` cannot be a service origin label.

    Returns None for a usable name. Applied to both upsert and remove so a
    bad name fails loudly instead of silently registering an unroutable (or
    unremovable) entry.
    """
    if not NAME_PATTERN.fullmatch(name):
        return (
            f"invalid app name {name!r}: names must be lowercase "
            "alphanumeric/underscore runs separated by single hyphens (no "
            "leading, trailing, or consecutive hyphens) because the name "
            "becomes the leading label of the service's origin hostname"
        )
    if len(name) > MAX_SERVICE_NAME_LENGTH:
        return (
            f"invalid app name {name!r}: names must be at most "
            f"{MAX_SERVICE_NAME_LENGTH} characters so the '<name>-<random>' "
            "origin label fits a 63-character DNS label"
        )
    for prefix in RESERVED_NAME_PREFIXES:
        if name.startswith(prefix):
            return (
                f"invalid app name {name!r}: the {prefix!r} prefix is "
                "reserved for the workspace coordinate in service origin "
                "hostnames"
            )
    if name in RESERVED_NAMES:
        return f"invalid app name {name!r}: this name is reserved"
    return None


def apps_file(repo_root: Path = Path(".")) -> Path:
    """Path to the agent's apps.toml registry.

    Defaults to ``data/.state/apps.toml`` under ``repo_root`` (the cwd for the
    script). Override via ``MINDS_APPS_FILE`` -- used by tests and by callers that
    need to point at a non-default registry (e.g. when running outside
    the agent's repo root); a relative override is relative to ``repo_root`` too.
    Mirrors ``app_manifest.registry.registry_path``.
    """
    return repo_root / os.environ.get(ENV_APPS_FILE, DEFAULT_APPS_FILE)


def _toml_string(value: str) -> str:
    """``value`` as a TOML basic string: ``\\``, ``"``, and control characters escaped."""
    escaped: list[str] = []
    for character in value:
        short = _TOML_SHORT_ESCAPES.get(character)
        if short is not None:
            escaped.append(short)
        elif character < " " or character == "\x7f":
            escaped.append(f"\\u{ord(character):04X}")
        else:
            escaped.append(character)
    return '"' + "".join(escaped) + '"'


def _toml_inline_table(table: dict[str, object]) -> str:
    return (
        "{"
        + ", ".join(
            f"{key} = {_toml_inline_table_value(value)}" for key, value in table.items()
        )
        + "}"
    )


def _toml_inline_table_value(value: object) -> str:
    """A value inside an inline table: a scalar, an array of strings (a launch path's param names), or a table of
    strings (a launch path's presets)."""
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, str):
                raise UnsupportedRegistryValueError(
                    f"the registry cannot hold an inline-table array element of type {type(item).__name__}: {item!r}"
                )
        return "[" + ", ".join(_toml_string(item) for item in value) + "]"
    if isinstance(value, dict):
        for nested_key, nested_value in value.items():
            if not isinstance(nested_key, str) or not isinstance(nested_value, str):
                raise UnsupportedRegistryValueError(
                    f"the registry cannot hold a nested table entry of type {type(nested_value).__name__}: {nested_value!r}"
                )
        # Quoted: a preset's name is the manifest's to choose, and a bare key allows only letters, digits, ``_``, and ``-``.
        return (
            "{"
            + ", ".join(
                f"{_toml_string(nested_key)} = {_toml_string(nested_value)}"
                for nested_key, nested_value in value.items()
            )
            + "}"
        )
    return _toml_scalar(value)


def _toml_scalar(value: object) -> str:
    """A string, boolean, or integer as TOML; the registry's tables and arrays hold nothing else."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return _toml_string(value)
    raise UnsupportedRegistryValueError(
        f"the registry cannot hold a value of type {type(value).__name__}: {value!r}"
    )


def _toml_value(value: object) -> str:
    """A registry row value as TOML: a scalar, an inline table of scalars, or an array of such tables."""
    if isinstance(value, dict):
        return _toml_inline_table(value)
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                raise UnsupportedRegistryValueError(
                    f"the registry cannot hold an array element of type {type(item).__name__}: {item!r}"
                )
        return "[" + ", ".join(_toml_inline_table(item) for item in value) + "]"
    return _toml_scalar(value)


def dump_registry(apps: list[dict[str, object]]) -> str:
    """Render the registry as ``[[apps]]`` tables, one key per line, in the order given.

    The output is what ``tomllib`` reads back byte-for-byte equal in every
    value (icons carry newlines and quotes; both survive the escaping). Row and
    inline-table keys are bare, which every one the contract names is; a
    preset's name, which the manifest chooses, is written quoted.
    """
    chunks: list[str] = []
    for app in apps:
        lines = ["[[apps]]"]
        for key, value in app.items():
            lines.append(f"{key} = {_toml_value(value)}")
        chunks.append("\n".join(lines) + "\n")
    return "\n".join(chunks)


def _load_apps(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    with open(path, "rb") as f:
        doc = tomllib.load(f)
    apps = doc.get("apps", [])
    if not isinstance(apps, list):
        raise MalformedRegistryError(
            f"registry {path} has an 'apps' key that is not an array of tables"
        )
    for app in apps:
        if not isinstance(app, dict):
            raise MalformedRegistryError(
                f"registry {path} has an 'apps' element that is not a table: {app!r}"
            )
    return [dict(app) for app in apps]


def _save_apps(path: Path, apps: list[dict[str, object]]) -> None:
    rendered = dump_registry(apps)

    # A registration that changes nothing leaves the file alone. Every app
    # re-registers on each start, so a program that restarts in a loop would
    # otherwise hand the watchers a new mtime several times a second for a
    # registry whose bytes never changed.
    if path.exists() and path.read_text(encoding="utf-8") == rendered:
        return

    # Atomic write: write to a temp file in the same directory, then os.replace()
    # into place. This guarantees that readers (like the shell) never observe
    # a truncated/partial file during the write window.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_path = tempfile.mkstemp(
        dir=path.parent, prefix=path.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            f.write(rendered)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


def _read_manifest(
    path: Path, name_from_flag: str | None
) -> tuple[dict[str, object], Path | None, str | None]:
    """Read ``path`` and return ``(row_fields, icon_path, error)``.

    ``row_fields`` holds every manifest-owned registry key the manifest sets
    (plus ``name``), with each value checked to be the type the registry
    stores. ``icon_path`` is the icon file resolved against the manifest's
    directory, or None for a manifest without one. Only one of ``row_fields``
    and ``error`` is meaningful.
    """
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        return {}, None, f"manifest {str(path)!r} could not be read: {error}"
    except tomllib.TOMLDecodeError as error:
        return {}, None, f"manifest {str(path)!r} is not valid TOML: {error}"

    name = raw.get("name")
    if not isinstance(name, str):
        return {}, None, f"manifest {str(path)!r} has no string 'name'"
    name_error = validate_service_name(name)
    if name_error is not None:
        return {}, None, f"manifest {str(path)!r}: {name_error}"
    if name_from_flag is not None and name_from_flag != name:
        return (
            {},
            None,
            f"--name {name_from_flag!r} does not match the manifest's name {name!r}",
        )

    fields: dict[str, object] = {"name": name}
    for key in _MANIFEST_STRING_KEYS:
        if key in raw:
            if not isinstance(raw[key], str):
                return {}, None, f"manifest {str(path)!r}: {key} must be a string"
            fields[key] = raw[key]
    description = fields.get("description")
    if isinstance(description, str):
        description_error = validate_description(description)
        if description_error is not None:
            return {}, None, f"manifest {str(path)!r}: {description_error}"
    for key in _MANIFEST_BOOL_KEYS:
        if key in raw:
            if not isinstance(raw[key], bool):
                return {}, None, f"manifest {str(path)!r}: {key} must be a boolean"
            fields[key] = raw[key]
    for key in _MANIFEST_INT_KEYS:
        if key in raw:
            if not isinstance(raw[key], int) or isinstance(raw[key], bool):
                return {}, None, f"manifest {str(path)!r}: {key} must be an integer"
            fields[key] = raw[key]
    if "program" not in fields:
        fields["program"] = name

    shortcut = raw.get("default_shortcut")
    if shortcut is not None:
        copied_shortcuts, shortcut_error = _copied_default_shortcuts(shortcut, path)
        if copied_shortcuts is None:
            return {}, None, shortcut_error
        fields["default_shortcuts"] = copied_shortcuts

    pin = raw.get("pin")
    if pin is not None:
        copied_pin, pin_error = _copied_pin(pin, path)
        if copied_pin is None:
            return {}, None, pin_error
        fields["pin"] = copied_pin

    window = raw.get("window")
    if window is not None:
        copied_window, window_error = _copied_window(window, path)
        if copied_window is None:
            return {}, None, window_error
        fields["window"] = copied_window

    theming = raw.get("theming")
    if theming is not None:
        mode = theming.get("mode", "tokens") if isinstance(theming, dict) else None
        if not isinstance(mode, str):
            return (
                {},
                None,
                f"manifest {str(path)!r}: theming must be a table whose mode is a string",
            )
        fields["theming_mode"] = mode

    for key, copy_entry in _MANIFEST_TABLE_ARRAY_COPIERS:
        entries = raw.get(key)
        if entries is not None:
            copied_entries, entries_error = _copied_tables(
                entries, path, key, copy_entry
            )
            if copied_entries is None:
                return {}, None, entries_error
            fields[key] = copied_entries

    icon = raw.get("icon")
    if icon is not None and not isinstance(icon, str):
        return {}, None, f"manifest {str(path)!r}: icon must be a string path"
    icon_path = path.parent / icon if icon is not None else None
    return fields, icon_path, None


def _copied_tables(
    entries: Any, path: Path, key: str, copy_entry: _TableCopier
) -> tuple[list[dict[str, object]] | None, str | None]:
    """A manifest array of tables (``launch_paths``, ``message_handlers``, ``keybindings``) as the registry row
    carries it, each entry copied by ``copy_entry``. Returns ``(copied, None)``, or
    ``(None, error)`` when the value is not an array or an entry is not shaped as the
    manifest requires."""
    if not isinstance(entries, list):
        return None, f"manifest {str(path)!r}: {key} must be an array of tables"
    copied: list[dict[str, object]] = []
    for entry in entries:
        copied_entry, entry_error = copy_entry(entry, path)
        if copied_entry is None:
            return None, entry_error
        copied.append(copied_entry)
    return copied, None


def _copied_default_shortcuts(
    shortcut: Any, path: Path
) -> tuple[list[dict[str, object]] | None, str | None]:
    """The manifest's ``default_shortcut`` (any TOML value: one table, or an array of
    them) as the registry row's ``default_shortcuts`` carries it: each one's ``launch``
    and ``mode``, in the order the contract spells the inline table. Returns
    ``(copied, None)``, or ``(None, error)`` when the value is not shaped as the manifest
    requires."""
    entries = shortcut if isinstance(shortcut, list) else [shortcut]
    if not entries:
        return (
            None,
            f"manifest {str(path)!r}: default_shortcut, when declared, names at least one shortcut",
        )
    copied: list[dict[str, object]] = []
    for entry in entries:
        if not (
            isinstance(entry, dict)
            and isinstance(entry.get("launch"), str)
            and isinstance(entry.get("mode"), str)
        ):
            return (
                None,
                f"manifest {str(path)!r}: default_shortcut must be a table, or an array of tables, "
                "with string 'launch' and 'mode'",
            )
        copied.append({"launch": entry["launch"], "mode": entry["mode"]})
    return copied, None


def _copied_pin(pin: Any, path: Path) -> tuple[dict[str, object] | None, str | None]:
    """The manifest's ``[pin]`` table as the registry row carries it: ``path``, and each of ``style``,
    ``scope``, and ``default_mode`` the manifest wrote. Returns ``(copied, None)``, or ``(None, error)``
    when the value is not shaped as the manifest requires."""
    if not (isinstance(pin, dict) and isinstance(pin.get("path"), str)):
        return None, f"manifest {str(path)!r}: pin must be a table with a string 'path'"
    copied: dict[str, object] = {"path": pin["path"]}
    for key in _PIN_OPTIONAL_STRING_KEYS:
        if key in pin:
            if not isinstance(pin[key], str):
                return None, f"manifest {str(path)!r}: pin.{key} must be a string"
            copied[key] = pin[key]
    return copied, None


def _copied_window(
    window: Any, path: Path
) -> tuple[dict[str, object] | None, str | None]:
    """The manifest's ``[window]`` table as the registry row carries it: each of its keys the manifest wrote.
    Returns ``(copied, None)``, or ``(None, error)`` when the value is not shaped as the manifest requires."""
    if not isinstance(window, dict):
        return None, f"manifest {str(path)!r}: window must be a table"
    copied: dict[str, object] = {}
    for key, key_type, type_phrase in _WINDOW_KEY_TYPES:
        if key in window:
            # A TOML boolean reads as a ``bool``, which Python counts as an ``int`` too.
            is_misread_boolean = key_type is not bool and isinstance(window[key], bool)
            if not isinstance(window[key], key_type) or is_misread_boolean:
                return (
                    None,
                    f"manifest {str(path)!r}: window.{key} must be {type_phrase}",
                )
            copied[key] = window[key]
    return copied, None


def _copied_launch_path(
    launch_path: Any, path: Path
) -> tuple[dict[str, object] | None, str | None]:
    """One manifest launch path as the registry row carries it: ``id``, ``label``, ``path``, ``method`` when
    given, ``params`` (the param names) when it declares any, ``presets`` when it declares any,
    ``text_param``, ``draft_param``, and ``mention_param`` when it names them, and ``app_params`` (the ``name``
    and ``display_name`` pair) when it declares one. Returns ``(copied, None)``, or ``(None, error)``
    when the entry is not shaped as the manifest requires."""
    if not (
        isinstance(launch_path, dict)
        and isinstance(launch_path.get("id"), str)
        and isinstance(launch_path.get("label"), str)
        and isinstance(launch_path.get("path"), str)
    ):
        return (
            None,
            f"manifest {str(path)!r}: every launch path needs a string 'id', 'label', and 'path'",
        )
    copied: dict[str, object] = {
        "id": launch_path["id"],
        "label": launch_path["label"],
        "path": launch_path["path"],
    }
    for key in _LAUNCH_PATH_OPTIONAL_STRING_KEYS:
        value = launch_path.get(key)
        if value is not None:
            if not isinstance(value, str):
                return (
                    None,
                    f"manifest {str(path)!r}: a launch path's {key} must be a string",
                )
            copied[key] = value
    param_names, params_error = _copied_param_names(
        launch_path.get("params"), path, "launch path"
    )
    if param_names is None:
        return None, params_error
    if param_names:
        copied["params"] = param_names
    presets = launch_path.get("presets")
    if presets is not None:
        if not isinstance(presets, dict) or not all(
            isinstance(name, str) and isinstance(value, str)
            for name, value in presets.items()
        ):
            return (
                None,
                f"manifest {str(path)!r}: a launch path's presets must be a table of strings",
            )
        if presets:
            copied["presets"] = dict(presets)
    app_params = launch_path.get("app_params")
    if app_params is not None:
        if not (
            isinstance(app_params, dict)
            and set(app_params) == {"name", "display_name"}
            and all(isinstance(value, str) for value in app_params.values())
        ):
            return (
                None,
                f"manifest {str(path)!r}: a launch path's app_params is a table of the strings 'name' and "
                "'display_name'",
            )
        copied["app_params"] = dict(app_params)
    return copied, None


def _copied_param_names(
    params: Any, path: Path, owner: str
) -> tuple[list[str] | None, str | None]:
    """The names of a manifest ``params`` array (a launch path's) as the
    registry row carries them; an absent array reads as no names. Returns ``(names, None)``,
    or ``(None, error)`` when an entry lacks a string ``name``; ``owner`` names the entry's
    kind in that error."""
    if params is None:
        return [], None
    if not isinstance(params, list) or not all(
        isinstance(param, dict) and isinstance(param.get("name"), str)
        for param in params
    ):
        return (
            None,
            f"manifest {str(path)!r}: every {owner} param needs a string 'name'",
        )
    return [param["name"] for param in params], None


def _copied_message_handler(
    handler: Any, path: Path
) -> tuple[dict[str, object] | None, str | None]:
    """One manifest message handler as the registry row carries it: ``type`` and either ``path`` (the route the
    shell posts the message to) or ``show`` (the page it shows) with ``showing`` and ``reload_when_raised`` when the
    manifest gives them. Returns ``(copied, None)``, or ``(None, error)`` when the entry is not shaped as the manifest
    requires."""
    if not (isinstance(handler, dict) and isinstance(handler.get("type"), str)):
        return (
            None,
            f"manifest {str(path)!r}: every message handler needs a string 'type'",
        )
    is_path_given = isinstance(handler.get("path"), str)
    is_show_given = isinstance(handler.get("show"), str)
    if is_path_given == is_show_given:
        return (
            None,
            f"manifest {str(path)!r}: every message handler needs exactly one of a string 'path' or 'show'",
        )
    showing = handler.get("showing")
    reload_when_raised = handler.get("reload_when_raised")
    if is_path_given:
        for name, value in (
            ("showing", showing),
            ("reload_when_raised", reload_when_raised),
        ):
            if value is not None:
                return (
                    None,
                    f"manifest {str(path)!r}: a message handler gives '{name}' only beside 'show'",
                )
        return {"type": handler["type"], "path": handler["path"]}, None
    copied: dict[str, object] = {"type": handler["type"], "show": handler["show"]}
    if showing is not None:
        if not (
            isinstance(showing, list) and all(isinstance(page, str) for page in showing)
        ):
            return (
                None,
                f"manifest {str(path)!r}: a message handler's showing must be an array of strings",
            )
        copied["showing"] = list(showing)
    if reload_when_raised is not None:
        if not isinstance(reload_when_raised, bool):
            return (
                None,
                f"manifest {str(path)!r}: a message handler's reload_when_raised must be a boolean",
            )
        copied["reload_when_raised"] = reload_when_raised
    return copied, None


def _copied_keybinding(
    action: Any, path: Path
) -> tuple[dict[str, object] | None, str | None]:
    """One manifest keybinding action as the registry row carries it: ``id``, ``label``, and ``default_chords``.
    Returns ``(copied, None)``, or ``(None, error)`` when the entry is not shaped as the manifest requires."""
    if not (
        isinstance(action, dict)
        and isinstance(action.get("id"), str)
        and isinstance(action.get("label"), str)
    ):
        return (
            None,
            f"manifest {str(path)!r}: every keybinding needs a string 'id' and 'label'",
        )
    default_chords = action.get("default_chords", [])
    if not (
        isinstance(default_chords, list)
        and all(isinstance(chord, str) for chord in default_chords)
    ):
        return (
            None,
            f"manifest {str(path)!r}: a keybinding's default_chords must be an array of strings",
        )
    return {
        "id": action["id"],
        "label": action["label"],
        "default_chords": list(default_chords),
    }, None


# The manifest arrays of tables copied onto the row, each with the copier for its entries.
_MANIFEST_TABLE_ARRAY_COPIERS: tuple[tuple[str, _TableCopier], ...] = (
    ("launch_paths", _copied_launch_path),
    ("message_handlers", _copied_message_handler),
    ("keybindings", _copied_keybinding),
)


def _upsert(
    path: Path,
    name: str,
    url: str,
    icon: str | None = None,
    internal: bool = False,
    program: str | None = None,
    display_name: str | None = None,
    manifest_fields: dict[str, object] | None = None,
    theming_mode: str | None = None,
    title_bar: str | None = None,
) -> None:
    """Register ``name`` at ``url``, optionally setting its icon markup.

    ``icon`` is None when the caller said nothing about an icon, which leaves
    any icon already on the entry alone: a service that re-registers on every
    restart (the normal supervisord case) must not silently lose the icon it
    registered earlier, or the workspace would flip back to a generic glyph.

    ``internal`` has no such tri-state: it is a plain flag a service's own
    registration call either always passes or always omits, so every call is
    authoritative and simply sets it -- unlike the icon, there is no "leave it
    as it was" case to preserve.

    ``program`` names the supervisord program that runs this app, and its
    presence is the capability grant "this app can be stopped and started
    through supervisord". Like ``internal``, every call is authoritative:
    passing it sets the field and omitting it clears it, so a registration
    that stops passing it cannot leave a stale capability behind.

    ``display_name`` is what users read instead of the raw service name, for a
    row with no manifest to carry one, and is authoritative the same way.
    ``theming_mode`` is the ``[theming]`` mode of the app such a row serves (a
    preview of it), and ``title_bar`` the title bar its windows wear (a
    preview frame's), are authoritative the same way.

    ``manifest_fields`` (a ``--manifest`` registration) is authoritative for
    every manifest-owned key the same way: each is set to the manifest's value
    or removed when the manifest omits it.
    """
    apps = _load_apps(path)
    manifest_owned = _manifest_owned_values(
        manifest_fields,
        internal=internal,
        program=program,
        display_name=display_name,
        theming_mode=theming_mode,
        title_bar=title_bar,
    )

    # Update an existing entry's URL in place, minting a label only if one was
    # never assigned (a legacy row, or a row written before labels existed).
    # The label is stable: re-registration must not change a service's origin.
    for app in apps:
        if app.get("name") == name:
            app["url"] = url
            if not app.get("label"):
                app["label"] = mint_service_label(name)
            if icon is not None:
                app["icon"] = icon
            for key in _MANIFEST_OWNED_KEYS:
                if key in manifest_owned:
                    app[key] = manifest_owned[key]
                elif key in app:
                    del app[key]
            _save_apps(path, apps)
            return

    # No existing entry -- append with a freshly-minted label. The ``icon``,
    # ``internal``, ``program``, and manifest keys are omitted entirely when
    # there is nothing to say (a missing key reads as "no icon" / "not
    # internal" / "not supervised").
    entry: dict[str, object] = {
        "name": name,
        "url": url,
        "label": mint_service_label(name),
    }
    if icon is not None:
        entry["icon"] = icon
    for key in _MANIFEST_OWNED_KEYS:
        if key in manifest_owned:
            entry[key] = manifest_owned[key]
    apps.append(entry)
    _save_apps(path, apps)


def _manifest_owned_values(
    manifest_fields: dict[str, object] | None,
    internal: bool,
    program: str | None,
    display_name: str | None,
    theming_mode: str | None = None,
    title_bar: str | None = None,
) -> dict[str, object]:
    """The manifest-owned keys a registration sets, from the manifest or from the plain flags."""
    if manifest_fields is not None:
        values = {
            key: value
            for key, value in manifest_fields.items()
            if key in _MANIFEST_OWNED_KEYS
        }
        # ``internal`` keeps its flag shape on the row (present only when true).
        if not values.get("internal", False):
            values.pop("internal", None)
        return values
    values = {}
    if internal:
        values["internal"] = True
    if program is not None:
        values["program"] = program
    if display_name is not None:
        values["display_name"] = display_name
    if theming_mode is not None:
        values["theming_mode"] = theming_mode
    if title_bar is not None:
        values["window"] = {"title_bar": title_bar}
    return values


def _has_entry(path: Path, name: str) -> bool:
    return any(app.get("name") == name for app in _load_apps(path))


def _remove(path: Path, name: str) -> None:
    if not path.exists():
        return
    apps = _load_apps(path)
    remaining = [app for app in apps if app.get("name") != name]
    if len(remaining) != len(apps):
        _save_apps(path, remaining)


@contextlib.contextmanager
def _registry_lock(path: Path) -> Generator[None, None, None]:
    """Hold the registry's lock: every writer, in any process, takes it before reading."""
    lock_path = path.parent / ".apps.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def register(
    path: Path,
    name: str,
    url: str,
    *,
    icon_path: Path | None = None,
    is_icon_declined: bool = False,
    internal: bool = False,
    program: str | None = None,
    display_name: str | None = None,
    manifest_fields: dict[str, object] | None = None,
    theming_mode: str | None = None,
    title_bar: str | None = None,
) -> None:
    """Register ``name`` at ``url`` in the registry at ``path``; raises RegistrationError when refused.

    The same rules as the command line: a name the registry cannot route is refused
    (unless it came from a manifest, which ``_read_manifest`` checked), and so is a
    brand-new pickable entry with no icon unless ``is_icon_declined``. A bad icon file
    fails a new entry but only warns on an existing one, so a restart never bricks.
    """
    if manifest_fields is None:
        name_error = validate_service_name(name)
        if name_error is not None:
            raise RegistrationError(name_error)
    if display_name is not None:
        display_name_error = validate_display_name(display_name)
        if display_name_error is not None:
            raise RegistrationError(display_name_error)
    if program is not None and not program.strip():
        raise RegistrationError("program must not be empty")

    icon: str | None = None
    icon_error: str | None = None
    if icon_path is not None:
        icon, icon_error = read_icon_file(icon_path)

    is_internal = internal or bool(
        manifest_fields is not None and manifest_fields.get("internal", False)
    )
    with _registry_lock(path):
        is_new_pickable = not is_internal and not _has_entry(path, name)
        # A bad icon file fails a NEW registration (the author is present to
        # fix it) but must not brick an existing app's restart: warn and
        # register without it, keeping any already-stored icon (the UI
        # falls back to the letter monogram when none is stored).
        if icon_error is not None:
            if is_new_pickable:
                raise RegistrationError(icon_error)
            _logger.warning("%s; registering without an icon", icon_error)
        if icon is None and not is_icon_declined and is_new_pickable:
            raise RegistrationError(
                f"app {name!r} is new and has no icon: pass --icon-file with a tile icon "
                "drawn to docs/system/app-icons.md, name one in the manifest, or pass "
                "--no-icon to keep the generic letter monogram"
            )
        _upsert(
            path,
            name,
            url,
            icon,
            internal=internal,
            program=program.strip() if program is not None else None,
            display_name=display_name,
            manifest_fields=manifest_fields,
            theming_mode=theming_mode,
            title_bar=title_bar,
        )


class ManifestOverrides(TypedDict, total=False):
    """The manifest-owned keys a registration may replace on an app's row."""

    internal: bool
    stop_when_no_windows: bool


def register_manifest(
    path: Path,
    manifest_path: Path,
    url: str,
    *,
    name_from_flag: str | None = None,
    overrides: ManifestOverrides | None = None,
) -> str:
    """Register the app ``manifest_path`` describes at ``url`` in the registry at ``path``, as
    ``--manifest`` does; return its name.

    ``name_from_flag`` (``--name``) must match the manifest's name. ``overrides`` replaces the
    manifest's values on the row for this registration only: the next registration from the
    manifest alone (the app's own restart) writes the manifest's values back. Raises
    RegistrationError when the manifest or the registration is refused.
    """
    manifest_fields, icon_path, manifest_error = _read_manifest(
        manifest_path, name_from_flag
    )
    if manifest_error is not None:
        raise RegistrationError(manifest_error)
    name = str(manifest_fields["name"])
    register(
        path,
        name,
        url,
        icon_path=icon_path,
        manifest_fields={**manifest_fields, **(overrides or {})},
    )
    return name


def remove(path: Path, name: str) -> None:
    """Remove ``name`` from the registry at ``path``; a name with no entry is a no-op."""
    name_error = validate_service_name(name)
    if name_error is not None:
        raise RegistrationError(name_error)
    with _registry_lock(path):
        _remove(path, name)


def register_machine_origin(path: Path, url: str) -> None:
    """Write the machine origin's row at ``url`` in the registry at ``path``, as an internal row.

    The row keeps its label across calls, as every row does, so the origin's address is stable.
    """
    with _registry_lock(path):
        _upsert(path, MACHINE_ORIGIN_NAME, url, internal=True)


def remove_machine_origin(path: Path) -> None:
    """Remove the machine origin's row from the registry at ``path``; a registry with none is a no-op."""
    with _registry_lock(path):
        _remove(path, MACHINE_ORIGIN_NAME)


def main() -> None:
    logging.basicConfig(format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Register or remove an app port")
    parser.add_argument(
        "--name",
        help="App name (e.g. 'terminal', 'browser'). Required without --manifest; must match the manifest's name with it.",
    )
    parser.add_argument(
        "--manifest",
        help=(
            "Path to the app's app.toml. Its name, icon, and static fields (display_name, "
            "critical, priority, program, internal, system, launcher_rank, default_shortcut, "
            "launch_paths with their text_param, pin, window, window_closed_path, suggestion_settings_path, "
            "cloud_connections_path, chat_message_path, first_run_provider_step_path, "
            "message_handlers, keybindings) are copied "
            "onto the row on every call."
        ),
    )
    parser.add_argument(
        "--url",
        help="Full URL where the app is accessible (e.g. http://localhost:7681)",
    )
    parser.add_argument(
        "--icon-file",
        help="Path to the app's .svg icon; its contents are read now, validated, and stored (the path is not recorded). Omit to leave any stored icon untouched.",
    )
    parser.add_argument(
        "--no-icon",
        action="store_true",
        help="Register a brand-new entry without an icon, keeping the generic letter monogram. Does NOT hide the entry (that is --internal's job). Prefer --icon-file; use only when an icon was explicitly declined or would never be rendered.",
    )
    parser.add_argument(
        "--program",
        help=(
            "Name of the supervisord program that runs this app. Its presence "
            "on the entry is the capability grant 'this app can be stopped and "
            "started through supervisord'. Authoritative per call: passing it "
            "sets the field, omitting it clears any previously-stored value. "
            "Never set it for unsupervised instances (previews, isolated "
            "test servers), which own their own teardown."
        ),
    )
    parser.add_argument(
        "--remove",
        action="store_true",
        help="Remove the named app instead of adding it",
    )
    parser.add_argument(
        "--display-name",
        help=(
            "What users read for this app instead of its raw service name, for "
            "a registration with no manifest to carry one. Authoritative per "
            "call: passing it sets the field, omitting it clears any "
            "previously-stored value."
        ),
    )
    parser.add_argument(
        "--internal",
        action="store_true",
        help=(
            "Register without offering this as an app to open: no tile in the "
            "desktop's launcher and no shortcut on a desktop. For machinery "
            "with a port to forward (share/embed "
            "routing) but no page of its own to show -- a name with nothing "
            "behind it would otherwise open blank."
        ),
    )
    parser.add_argument(
        "--theming-mode",
        help=(
            "The [theming] mode of the app this registration serves, for a row with "
            "no manifest to carry one (a preview of the app). Authoritative per call."
        ),
    )
    args = parser.parse_args()

    if args.manifest is None and args.name is None:
        parser.error("--name is required without --manifest")

    if not args.remove and not args.url:
        parser.error("--url is required when not using --remove")

    if args.no_icon and args.icon_file is not None:
        parser.error("--no-icon is mutually exclusive with --icon-file")

    if args.remove and (args.icon_file is not None or args.no_icon):
        parser.error("--icon-file and --no-icon cannot be combined with --remove")

    if args.remove and args.program is not None:
        parser.error("--program cannot be combined with --remove")

    if args.remove and args.display_name is not None:
        parser.error("--display-name cannot be combined with --remove")

    if args.manifest is not None and (
        args.remove
        or args.icon_file is not None
        or args.no_icon
        or args.program is not None
        or args.internal
        or args.display_name is not None
        or args.theming_mode is not None
    ):
        parser.error(
            "--manifest cannot be combined with --remove, --icon-file, --no-icon, --program, "
            "--display-name, --theming-mode, or --internal"
        )

    try:
        if args.manifest is not None:
            register_manifest(
                apps_file(), Path(args.manifest), args.url, name_from_flag=args.name
            )
        elif args.remove:
            remove(apps_file(), args.name)
        else:
            register(
                apps_file(),
                args.name,
                args.url,
                icon_path=Path(args.icon_file) if args.icon_file is not None else None,
                is_icon_declined=args.no_icon,
                internal=args.internal,
                program=args.program,
                display_name=args.display_name,
                theming_mode=args.theming_mode,
            )
    except RegistrationError as error:
        parser.error(str(error))
