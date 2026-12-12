"""Who is asking, and the folder name their data is filed under.

The share gateway (and the local forward) stamp one trusted header on every request,
``X-Imbue-Identity: {"owner": true|false, "user_id": "...", "email": "..."}``; Caddy strips any copy
a browser sends. It is parsed here by ``workspace_layout.identity.parse_identity_header``, the same
parser the shell and every built-in app use, so the owner is decided the same way everywhere: the
header's ``owner`` flag. A request with no header at all is an in-container caller (the owner's own
desktop, a script, an agent's command) and reads as the owner; ``app_schema.request_guard`` is what
refuses a header-less request that does not come from loopback.

Stricter than ``workspace_layout.identity.is_owner_participant`` on purpose: a present header with
``owner: false`` and no user id is refused here rather than read as the owner, because a per-person
store must never hand the owner's data to a requester it cannot name.
"""

import hashlib
import re
from typing import Final
from typing import Protocol

from imbue.imbue_common.frozen_model import FrozenModel
from workspace_layout.errors import InvalidIdentityHeaderError
from workspace_layout.identity import IDENTITY_HEADER as _LAYOUT_IDENTITY_HEADER
from workspace_layout.identity import parse_identity_header

from person_sandbox.errors import IdentityError
from person_sandbox.errors import InvalidNameError
from person_sandbox.errors import NotOwnerError
from person_sandbox.errors import VisitingAgentError

IDENTITY_HEADER: Final[str] = _LAYOUT_IDENTITY_HEADER
OWNER_PERSON_KEY: Final[str] = "owner"
PERSON_KEY_PREFIX: Final[str] = "u-"
AGENT_KEY_PREFIX: Final[str] = "a-"
# 24 hex digits of SHA-256 (96 bits): short enough for a folder name, far past any collision a
# deployment's visitors could reach.
_HASH_DIGITS: Final[int] = 24
_SAFE_NAME: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class Viewer(FrozenModel):
    """The person a request comes from. ``email`` and ``user_id`` are for this request only: never write them to disk."""

    person_key: str
    is_owner: bool
    user_id: str | None = None
    email: str | None = None
    is_agent: bool = False


OWNER: Final[Viewer] = Viewer(person_key=OWNER_PERSON_KEY, is_owner=True)


class HasHeaders(Protocol):
    """Anything with request headers: a Flask/Werkzeug request, a Starlette request."""

    @property
    def headers(self) -> "HeaderLookup": ...


class HeaderLookup(Protocol):
    def get(self, key: str, /) -> str | None: ...


def check_safe_name(name: str, what: str) -> str:
    """``name`` back if it is one safe path component (letters, digits, '-', '_', at most 64), else InvalidNameError."""
    if not _SAFE_NAME.fullmatch(name):
        raise InvalidNameError(f"{what} {name!r} is not a safe name (letters, digits, '-', '_', 1-64 chars)")
    return name


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:_HASH_DIGITS]


def person_key(user_id: str) -> str:
    """The folder name a signed-in person's data lives under: 'u-' + 24 hex digits of SHA-256 of their user id.

    Stable across visits and the same in every app; the user id itself (and the email) is never stored.
    """
    stripped = user_id.strip()
    if not stripped:
        raise IdentityError("a person has no user id")
    return PERSON_KEY_PREFIX + _digest(stripped)


def agent_person_key(agent_id: str) -> str:
    """The folder name for a visiting agent's grant, for apps that opt in to agents."""
    stripped = agent_id.strip()
    if not stripped:
        raise IdentityError("a visiting agent has no grant id")
    return AGENT_KEY_PREFIX + _digest("agent:" + stripped)


def viewer_from_header(raw: str | None, *, allow_agents: bool = False) -> Viewer:
    """Read ``X-Imbue-Identity``. No header is the owner; a malformed or unnameable one raises IdentityError.

    A visiting agent (``agent_id``, no account) raises VisitingAgentError unless ``allow_agents``, in which case it
    gets a folder of its own keyed by its grant.
    """
    try:
        identity = parse_identity_header(raw)
    except InvalidIdentityHeaderError as error:
        raise IdentityError("unreadable identity header") from error
    if not identity.is_header_present:
        return OWNER
    user_id = identity.user_id.strip() if identity.user_id and identity.user_id.strip() else None
    email = identity.email.strip() if identity.email and identity.email.strip() else None
    if identity.owner:
        return Viewer(person_key=OWNER_PERSON_KEY, is_owner=True, user_id=user_id, email=email)
    if identity.agent_id is not None and user_id is None:
        if not allow_agents:
            raise VisitingAgentError("this app keeps per-person data and does not serve visiting agents")
        return Viewer(person_key=agent_person_key(identity.agent_id), is_owner=False, is_agent=True)
    if user_id is None:
        raise IdentityError("a visitor's identity header has no user id")
    return Viewer(person_key=person_key(user_id), is_owner=False, user_id=user_id, email=email)


def viewer_from_request(request: HasHeaders, *, allow_agents: bool = False) -> Viewer:
    """``viewer_from_header`` on a request's ``X-Imbue-Identity`` header."""
    return viewer_from_header(request.headers.get(IDENTITY_HEADER), allow_agents=allow_agents)


def require_owner(viewer: Viewer) -> Viewer:
    """The viewer back if they are the workspace's owner, else NotOwnerError (answer 403)."""
    if not viewer.is_owner:
        raise NotOwnerError("only the workspace's owner may do this")
    return viewer
