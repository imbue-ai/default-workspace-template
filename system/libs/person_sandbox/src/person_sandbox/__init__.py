"""Per-person encrypted storage for shared apps. See README.md and .agents/shared/references/per-person-sandbox.md."""

from person_sandbox.errors import IdentityError
from person_sandbox.errors import InvalidNameError
from person_sandbox.errors import MasterKeyError
from person_sandbox.errors import NotOwnerError
from person_sandbox.errors import PersonSandboxError
from person_sandbox.errors import SealError
from person_sandbox.errors import VisitingAgentError
from person_sandbox.identity import IDENTITY_HEADER
from person_sandbox.identity import OWNER
from person_sandbox.identity import OWNER_PERSON_KEY
from person_sandbox.identity import Viewer
from person_sandbox.identity import person_key
from person_sandbox.identity import require_owner
from person_sandbox.identity import viewer_from_header
from person_sandbox.identity import viewer_from_request
from person_sandbox.store import ImportOutcome
from person_sandbox.store import LegacyReport
from person_sandbox.store import PersonStore

__all__ = [
    "IDENTITY_HEADER",
    "OWNER",
    "OWNER_PERSON_KEY",
    "IdentityError",
    "ImportOutcome",
    "InvalidNameError",
    "LegacyReport",
    "MasterKeyError",
    "NotOwnerError",
    "PersonSandboxError",
    "PersonStore",
    "SealError",
    "Viewer",
    "VisitingAgentError",
    "person_key",
    "require_owner",
    "viewer_from_header",
    "viewer_from_request",
]
