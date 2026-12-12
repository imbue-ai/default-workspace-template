"""Grants evaluation: who may visit which service of this shared workspace.

The grants document is a TOML file the workspace owner edits through Imbue
Studio. Workspace-level grants admit a user to every service; per-service grants
admit it to exactly that service's origin, and only for an app the registry
does not mark ``internal``. A malformed grants file fails closed: nobody is
admitted until it parses again.

    [workspace]
    users = ["3f1c..."]
    emails = ["bob@example.com"]
    email_domains = ["example.org"]

    [services.web]
    users = []
    emails = ["carol@example.com"]
    email_domains = []

    [services.notes]
    users = []
    emails = []
    email_domains = ["*"]

A per-service ``email_domains = ["*"]`` (``LINK_ONLY_EMAIL_DOMAIN``) opens that one app to anyone holding the link:
any account the broker vouches for with a non-empty email is admitted to it, and to nothing else. It counts only for
an app the caller names link-shareable (``Grants.allows``), never in ``Grants.allows_any``, and never as a domain
match. At workspace level the same entry is inert (it is kept in the document, and reported through
``Grants.ignored_workspace_wildcard``), so no file edit can turn link sharing into workspace-wide access.
``set_link_only_in_file`` turns it on or off for one app.

A ``users`` entry is an account's user id, the durable identity; it is matched
first. An ``emails`` entry is an invitation: once a visitor with that verified
email is admitted, the gateway rewrites the document to hold their user id
instead (``upgrade_invites``), so a later email change on their account never
revokes what the owner granted. Every writer of the file -- this gateway, the
Imbue Studio desktop through ``mngr exec`` -- holds the same ``flock`` on the sibling
``.lock`` file around its read-modify-write and replaces the file atomically.
"""

import fcntl
import json
import os
import re
import tomllib
from collections.abc import Generator, Mapping
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from share_grants.json_values import is_json_object

_BARE_TOML_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]+")
# The ``email_domains`` entry that opens one app to anyone with its link (see the module docstring).
LINK_ONLY_EMAIL_DOMAIN = "*"

# The ``data/.state/apps.toml`` row flags any one of which keeps an app from being link-shared: ``internal``
# (reachable only through a workspace-level grant), ``system`` (a built-in workspace tool such as the terminal, chat
# or files) and ``critical`` (the shell, chat and terminal). A wildcard there would hand any Imbue account a shell or
# the workspace's own data.
LINK_SHARING_EXCLUDING_FLAGS = ("internal", "system", "critical")


def is_link_shareable_app(registry_row: Mapping[str, object]) -> bool:
    """Whether an ``apps.toml`` row's app may be opened by link: none of ``LINK_SHARING_EXCLUDING_FLAGS`` is set.

    Only a literal ``False`` or a missing key counts as off, so a value that is not a boolean fails closed (not
    shareable). The share gateway applies this to the raw rows it routes by, and the shell to the rows it lists, so
    the control that offers link sharing and the gate that admits by it read one rule.
    """
    return all(
        registry_row.get(flag, False) is False for flag in LINK_SHARING_EXCLUDING_FLAGS
    )


class GrantsError(ValueError):
    """Raised when the grants file is malformed (evaluation then fails closed)."""


class GrantList:
    """One scope's allow-list: user ids, exact emails, and whole email domains."""

    def __init__(
        self, users: list[str], emails: list[str], email_domains: list[str]
    ) -> None:
        self.users = {user_id.strip() for user_id in users if user_id.strip()}
        self.emails = {email.strip().lower() for email in emails if email.strip()}
        self.email_domains = {
            domain.strip().lower().lstrip("@")
            for domain in email_domains
            if domain.strip()
        }

    def allows(self, user_id: str, email: str) -> bool:
        if user_id.strip() in self.users:
            return True
        return self.allows_email(email)

    def allows_email(self, email: str) -> bool:
        if email.strip().lower() in self.emails:
            return True
        return self.allows_email_domain(email)

    def allows_email_domain(self, email: str) -> bool:
        """Whether the address's domain is one this scope's ``email_domains`` grants (an exact ``emails`` entry is
        not a domain match, and neither is the link-only wildcard, even for an address ending ``@*``)."""
        _, at, domain = email.strip().lower().rpartition("@")
        return (
            bool(at)
            and domain != LINK_ONLY_EMAIL_DOMAIN
            and domain in self.email_domains
        )

    @property
    def is_link_open(self) -> bool:
        """Whether this scope carries the link-only wildcard (``email_domains = ["*"]``)."""
        return LINK_ONLY_EMAIL_DOMAIN in self.email_domains


class Grants:
    """The full parsed grants document."""

    def __init__(self, workspace: GrantList, services: dict[str, GrantList]) -> None:
        self.workspace = workspace
        self.services = services

    @property
    def ignored_workspace_wildcard(self) -> bool:
        """Whether ``[workspace]`` carries the link-only wildcard, which is inert there (worth a warning)."""
        return self.workspace.is_link_open

    def allows(
        self,
        user_id: str,
        email: str,
        service_name: str | None,
        grantable_service_names: AbstractSet[str],
        link_shareable_service_names: AbstractSet[str],
    ) -> bool:
        """Whether the requester may visit ``service_name``.

        ``service_name`` is None for a request no service label names (the gateway's own auth origin); only a
        workspace-level grant admits it. The shell is the ``system_interface`` service, which the registry marks
        ``internal``, so it is never in ``grantable_service_names`` and only a workspace-level grant reaches it.

        A workspace-level grant implies every service. A per-service grant admits only that service's origin --
        the shell and sibling services stay forbidden -- and only when the service is in
        ``grantable_service_names``: an internal app is reachable only through a workspace-level grant. Within a
        scope the user id is matched before the email, and the email before its domain. A service's link-only
        wildcard admits any non-empty email, but only when the service is also in
        ``link_shareable_service_names``.
        """
        if self.workspace.allows(user_id, email):
            return True
        if service_name is None or service_name not in grantable_service_names:
            return False
        service_grants = self.services.get(service_name)
        if service_grants is None:
            return False
        if service_grants.allows(user_id, email):
            return True
        return (
            service_name in link_shareable_service_names
            and service_grants.is_link_open
            and bool(email.strip())
        )

    def allows_any(
        self, user_id: str, email: str, grantable_service_names: AbstractSet[str]
    ) -> bool:
        """Whether the requester has an explicit grant that admits them anywhere (used at login callback time when
        the target is unknown). A link-only wildcard never counts: it admits to one app the caller has resolved, so
        such a caller asks ``allows``."""
        if self.workspace.allows(user_id, email):
            return True
        return any(
            service_grants.allows(user_id, email)
            for service_name, service_grants in self.services.items()
            if service_name in grantable_service_names
        )

    def has_email_invite(self, email: str) -> bool:
        """Whether ``email`` appears as an exact ``emails`` entry in any scope (a domain match is not an invite)."""
        normalized = email.strip().lower()
        if normalized in self.workspace.emails:
            return True
        return any(
            normalized in service_grants.emails
            for service_grants in self.services.values()
        )

    def granted_app_names(self) -> set[str]:
        """The services (the shell's apps) the document admits someone to on their own origin: each
        ``[services.<name>]`` table naming anyone (a workspace-level grant exempts none)."""
        return {
            name
            for name, grant_list in self.services.items()
            if grant_list.users or grant_list.emails or grant_list.email_domains
        }

    def link_open_app_names(self) -> frozenset[str]:
        """The services whose own table carries the link-only wildcard, whether or not they are link-shareable."""
        return frozenset(
            name
            for name, grant_list in self.services.items()
            if grant_list.is_link_open
        )


def _parse_string_list(raw: object, scope: str, key: str) -> list[str]:
    if isinstance(raw, list):
        strings = [entry for entry in raw if isinstance(entry, str)]
        if len(strings) == len(raw):
            return strings
    raise GrantsError(f"grants scope {scope!r}: {key} must be a list of strings")


def _parse_grant_list(raw: object, scope: str) -> GrantList:
    if not is_json_object(raw):
        raise GrantsError(f"grants scope {scope!r} must be a table")
    return GrantList(
        users=_parse_string_list(raw.get("users", []), scope, "users"),
        emails=_parse_string_list(raw.get("emails", []), scope, "emails"),
        email_domains=_parse_string_list(
            raw.get("email_domains", []), scope, "email_domains"
        ),
    )


def parse_grants(text: str) -> Grants:
    """Parse a grants TOML document. Raises GrantsError on any malformation."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise GrantsError(f"grants file is not valid TOML: {exc}") from exc
    workspace = _parse_grant_list(raw.get("workspace", {}), "workspace")
    raw_services = raw.get("services", {})
    if not isinstance(raw_services, dict):
        raise GrantsError("grants [services] must be a table of per-service tables")
    services = {
        name: _parse_grant_list(value, f"services.{name}")
        for name, value in raw_services.items()
    }
    return Grants(workspace=workspace, services=services)


def load_grants(path: Path) -> Grants:
    """Load the grants file. Raises GrantsError when missing or malformed (fail closed)."""
    if not path.exists():
        raise GrantsError(f"grants file {path} does not exist")
    try:
        text = path.read_text()
    except OSError as exc:
        raise GrantsError(f"grants file {path} is unreadable: {exc}") from exc
    return parse_grants(text)


def toml_string(value: str) -> str:
    """``value`` as a TOML basic string.

    A JSON string literal is one, with two differences: non-ASCII text must be
    kept verbatim (TOML refuses the surrogate pairs JSON would otherwise spell
    an astral character with), and DEL, which JSON leaves raw, must be escaped.
    """
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _toml_string_array(values: set[str]) -> str:
    return "[" + ", ".join(toml_string(value) for value in sorted(values)) + "]"


def _toml_key(name: str) -> str:
    """``name`` as a TOML key: bare where TOML allows it (ASCII letters, digits, ``-`` and ``_``), else quoted."""
    return name if _BARE_TOML_KEY_PATTERN.fullmatch(name) else toml_string(name)


def _render_grant_list(grant_list: GrantList) -> list[str]:
    return [
        f"users = {_toml_string_array(grant_list.users)}",
        f"emails = {_toml_string_array(grant_list.emails)}",
        f"email_domains = {_toml_string_array(grant_list.email_domains)}",
    ]


def render_grants(grants: Grants) -> str:
    """Render a grants document in the shape ``parse_grants`` reads (the Imbue Studio desktop writes the same shape)."""
    lines = ["[workspace]", *_render_grant_list(grants.workspace)]
    for service_name in sorted(grants.services):
        lines.extend(
            [
                "",
                f"[services.{_toml_key(service_name)}]",
                *_render_grant_list(grants.services[service_name]),
            ]
        )
    return "\n".join(lines) + "\n"


def upgrade_invites(grants: Grants, email: str, user_id: str) -> Grants | None:
    """The document with every exact ``emails`` entry for ``email`` replaced by ``user_id`` in that scope, or None when unchanged."""
    normalized = email.strip().lower()
    is_changed = False
    scopes = [grants.workspace, *grants.services.values()]
    for scope in scopes:
        if normalized in scope.emails:
            scope.emails.discard(normalized)
            scope.users.add(user_id)
            is_changed = True
    return grants if is_changed else None


def set_link_only(grants: Grants, service_name: str, enabled: bool) -> Grants | None:
    """The document with ``service_name``'s link-only wildcard added (``enabled``) or removed, or None when unchanged.

    Enabling creates the service's table when it has none. Disabling drops a table the wildcard leaves empty (an
    empty table grants nothing either way, as ``granted_app_names`` reads it). No other entry is touched.
    """
    service_grants = grants.services.get(service_name)
    if enabled:
        if service_grants is None:
            grants.services[service_name] = GrantList(
                users=[], emails=[], email_domains=[LINK_ONLY_EMAIL_DOMAIN]
            )
            return grants
        if service_grants.is_link_open:
            return None
        service_grants.email_domains.add(LINK_ONLY_EMAIL_DOMAIN)
        return grants
    if service_grants is None or not service_grants.is_link_open:
        return None
    service_grants.email_domains.discard(LINK_ONLY_EMAIL_DOMAIN)
    if not (
        service_grants.users or service_grants.emails or service_grants.email_domains
    ):
        del grants.services[service_name]
    return grants


def grants_lock_path(grants_path: Path) -> Path:
    """The sibling lock file every writer of the grants document holds (``share_grants.toml.lock``)."""
    return grants_path.with_name(grants_path.name + ".lock")


@contextmanager
def locked_grants_file(grants_path: Path) -> Generator[None, None, None]:
    """Hold the exclusive ``flock`` on the grants document's sibling lock file."""
    lock_path = grants_lock_path(grants_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def write_text_atomic(path: Path, text: str, mode: int) -> None:
    """Replace ``path`` through a same-directory temp file and a rename, creating its directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{uuid4().hex}")
    fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def write_grants_atomic(grants_path: Path, text: str) -> None:
    """Replace the grants document through a same-directory temp file and a rename."""
    write_text_atomic(grants_path, text, 0o600)


def upgrade_invites_in_file(grants_path: Path, email: str, user_id: str) -> bool:
    """Rewrite the grants document so ``email``'s invitations become ``user_id`` grants; True when it changed.

    The document is re-read under the lock so a concurrent edit (the Imbue Studio
    desktop saving a whole document) is never torn or overwritten with a
    stale copy. Raises GrantsError when the file is missing or malformed.
    """
    with locked_grants_file(grants_path):
        upgraded = upgrade_invites(load_grants(grants_path), email, user_id)
        if upgraded is None:
            return False
        write_grants_atomic(grants_path, render_grants(upgraded))
        return True


def set_link_only_in_file(grants_path: Path, service_name: str, enabled: bool) -> bool:
    """Turn ``service_name``'s link-only wildcard on or off in the grants document; True when the file changed.

    Read, changed and replaced under the same lock as ``upgrade_invites_in_file``. Enabling with no document creates
    one holding only that service's table; disabling with no document changes nothing. Raises GrantsError when the
    document is malformed (it is never overwritten then).
    """
    with locked_grants_file(grants_path):
        if not grants_path.exists():
            if not enabled:
                return False
            grants = Grants(
                workspace=GrantList(users=[], emails=[], email_domains=[]), services={}
            )
        else:
            grants = load_grants(grants_path)
        changed = set_link_only(grants, service_name, enabled)
        if changed is None:
            return False
        write_grants_atomic(grants_path, render_grants(changed))
        return True
