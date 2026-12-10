"""The agent-access operations: mint, list and cancel invites, join with one, edit or revoke a grant, list, reconcile.

One module behind both the gateway's ``/_agent/*`` routes and the
``agent-access`` CLI the desktop runs over ``mngr exec``, so the two can never
disagree about what a grant is. Every operation takes the whole agent-access
lock, re-reads the files under it, writes them atomically, and records an
audit event.
"""

import base64
import binascii
import hashlib
import json
import math
import threading
from collections.abc import Sequence
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

from share_grants.agent_grants import AGENT_GRANTS_FILE
from share_grants.agent_grants import AGENT_INVITES_FILE
from share_grants.agent_grants import AgentGrant
from share_grants.agent_grants import AgentInvite
from share_grants.agent_grants import INVITE_LIFETIME
from share_grants.agent_grants import INVITE_MAX_FAILED_ATTEMPTS
from share_grants.agent_grants import find_invite_by_code
from share_grants.agent_grants import hash_admission_token
from share_grants.agent_grants import hash_invite_code
from share_grants.agent_grants import later_expiry
from share_grants.agent_grants import load_agent_grants
from share_grants.agent_grants import load_agent_invites
from share_grants.agent_grants import locked_agent_access
from share_grants.agent_grants import merge_scopes
from share_grants.agent_grants import mint_admission_token
from share_grants.agent_grants import mint_agent_id
from share_grants.agent_grants import mint_invite_code
from share_grants.agent_grants import mint_invite_id
from share_grants.agent_grants import prune_expired
from share_grants.agent_grants import prune_expired_invites
from share_grants.agent_grants import render_agent_grants
from share_grants.agent_grants import render_agent_invites
from share_grants.agent_grants import sanitize_agent_name
from share_grants.grants import write_text_atomic
from share_grants.json_values import is_json_object

from share_gateway.agent_audit import write_agent_access_event
from share_gateway.agent_keys import AgentKeyError
from share_gateway.agent_keys import canonical_public_key_line
from share_gateway.agent_keys import is_signed_by_key
from share_gateway.log import log

MAX_GRANT_LIFETIME = timedelta(days=3650)
# Ten seconds: the shell reads the file for a visiting agent's presence under the same 70-second window a person's
# heartbeats are read under, so a working agent never reads as gone between two requests.
_LAST_SEEN_THROTTLE_SECONDS = 10.0

# What this template's agent access can do beyond inviting, listing and revoking, each named for good: a release
# adds names and never renames one. The grant list carries them, so a client offers a control only for an
# operation its workspace names; a workspace from before the list names none.
OPERATION_GRANT_APPS_WRITE = "grants.apps.write"
OPERATION_INVITES_READ = "invites.read"
OPERATION_INVITES_CANCEL = "invites.cancel"
AGENT_ACCESS_OPERATIONS = (OPERATION_GRANT_APPS_WRITE, OPERATION_INVITES_READ, OPERATION_INVITES_CANCEL)


class AgentAccessPaths:
    """Where one workspace keeps its agent-access files."""

    def __init__(
        self,
        grants_path: Path,
        invites_path: Path,
        events_dir: Path | None,
    ) -> None:
        self.grants_path = grants_path
        self.invites_path = invites_path
        self.events_dir = events_dir


def default_agent_access_paths(events_dir: Path | None) -> AgentAccessPaths:
    return AgentAccessPaths(
        grants_path=AGENT_GRANTS_FILE,
        invites_path=AGENT_INVITES_FILE,
        events_dir=events_dir,
    )


# What a join's proof of its key signs, in this order, one to a line: this context, the audience (the workspace's
# auth origin), the hex SHA-256 of the invite code as the join sent it, the fingerprint of the key the join
# presents, and when it was signed, in whole seconds since the epoch. The helper builds the same bytes
# (``joinProofMessage`` in ``helper/wsvisit.cjs``).
JOIN_PROOF_CONTEXT = "imbue-workspace-agent-join-v1"
# How far a proof's signing time may sit outside the invite's own life, for a clock that is a little off.
JOIN_PROOF_CLOCK_ALLOWANCE = timedelta(minutes=5)
_ED25519_SIGNATURE_LENGTH = 64


class JoinRefusedError(ValueError):
    """Raised when a join cannot be honoured; ``status`` is the HTTP status the route answers with.

    ``is_counted_against_invite`` says the refusal is a failed attempt at a live code (a wrong key or name after a
    valid code), which burns the code at the cap. ``is_helper_reinstall_advised`` says the join did not prove its
    key the way this workspace's helper does, so the route says where that helper is.
    """

    def __init__(
        self,
        message: str,
        status: int,
        is_counted_against_invite: bool = False,
        is_helper_reinstall_advised: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.is_counted_against_invite = is_counted_against_invite
        self.is_helper_reinstall_advised = is_helper_reinstall_advised


class RevokeRefusedError(ValueError):
    """Raised when a revoke names no grant the caller may revoke."""


class GrantEditRefusedError(ValueError):
    """Raised when a grant's apps cannot be changed as asked; ``status`` is the HTTP status the route answers with."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class InviteCancelRefusedError(ValueError):
    """Raised when a cancel names no invite the caller may cancel."""


class InvalidGrantLifetimeError(ValueError):
    """Raised when an invite's grant lifetime is not a positive number of days."""


def grant_lifetime_from_days(raw: object) -> timedelta | None:
    """None for no expiry, else the lifetime an inviter asked for, capped at ``MAX_GRANT_LIFETIME``.

    The one rule for every surface that mints an invite (the route's JSON body,
    the CLI's ``--expires-in-days``): a positive finite number of days, so a
    grant can never be minted already expired. Raises InvalidGrantLifetimeError.
    """
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw) or raw <= 0:
        raise InvalidGrantLifetimeError("expires_in_days must be a positive number of days")
    return min(timedelta(days=float(raw)), MAX_GRANT_LIFETIME)


class MintedInvite:
    """A freshly minted code and the record behind it."""

    def __init__(self, code: str, invite: AgentInvite) -> None:
        self.code = code
        self.invite = invite


class JoinedAgent:
    """A grant together with the admission token shown exactly once.

    ``is_rejoin`` says the key already held a grant, which this join's invite was merged into.
    """

    def __init__(self, grant: AgentGrant, token: str, is_rejoin: bool) -> None:
        self.grant = grant
        self.token = token
        self.is_rejoin = is_rejoin


class EditedGrant:
    """What changing a grant's apps came to: the grant as it now stands, or None when its last app was removed."""

    def __init__(self, agent_id: str, grant: AgentGrant | None) -> None:
        self.agent_id = agent_id
        self.grant = grant


def _write_grants(paths: AgentAccessPaths, grants: list[AgentGrant]) -> None:
    write_text_atomic(paths.grants_path, render_agent_grants(grants), 0o600)


def _split_expired(grants: Sequence[AgentGrant], now: datetime) -> tuple[list[AgentGrant], list[AgentGrant]]:
    """``(active, expired)``: every writer drops the expired grants and records each one once it has."""
    return prune_expired(grants, now), [grant for grant in grants if grant.is_expired(now)]


def _record_expired(paths: AgentAccessPaths, expired: Sequence[AgentGrant]) -> None:
    for grant in expired:
        write_agent_access_event(paths.events_dir, "expired", {"agent_id": grant.agent_id, "name": grant.name})


def _write_invites(paths: AgentAccessPaths, invites: list[AgentInvite]) -> None:
    write_text_atomic(paths.invites_path, render_agent_invites(invites), 0o600)


def list_grants(paths: AgentAccessPaths, now: datetime) -> list[AgentGrant]:
    """Every unexpired grant. Raises AgentGrantsError on a malformed file."""
    return prune_expired(load_agent_grants(paths.grants_path), now)


def reconcile(paths: AgentAccessPaths, now: datetime) -> bool:
    """Prune expired grants and invites; True when anything changed."""
    with locked_agent_access(paths.grants_path):
        active_grants, expired_grants = _split_expired(load_agent_grants(paths.grants_path), now)
        is_changed = False
        if expired_grants:
            _write_grants(paths, active_grants)
            _record_expired(paths, expired_grants)
            is_changed = True
        invites = load_agent_invites(paths.invites_path)
        active_invites = prune_expired_invites(invites, now)
        if len(active_invites) != len(invites):
            _write_invites(paths, active_invites)
            is_changed = True
    return is_changed


def mint_invite(
    paths: AgentAccessPaths,
    scope: "str | list[str]",
    granter: str,
    name_hint: str,
    grant_lifetime: timedelta | None,
    now: datetime,
    via: str,
) -> MintedInvite:
    """Record a new one-time code (valid for ``INVITE_LIFETIME``) and answer its plaintext once.

    ``granter`` is what the caller asserts; ``via`` says which surface asserted
    it (the gateway, which verified the caller, or the CLI, which trusts whoever
    reached the workspace with exec) and is recorded with the event.
    """
    code = mint_invite_code()
    invite = AgentInvite(
        invite_id=mint_invite_id(),
        code_sha256=hash_invite_code(code),
        scope=scope,
        granter=granter,
        name_hint=sanitize_agent_name(name_hint),
        created_at=now,
        expires_at=now + INVITE_LIFETIME,
        failed_attempts=0,
        grant_expires_at=None if grant_lifetime is None else now + grant_lifetime,
    )
    with locked_agent_access(paths.grants_path):
        invites = prune_expired_invites(load_agent_invites(paths.invites_path), now)
        _write_invites(paths, [*invites, invite])
    write_agent_access_event(
        paths.events_dir,
        "invite_minted",
        {
            "invite_id": invite.invite_id,
            "granter": granter,
            "via": via,
            "scope": scope,
            "expires_at": invite.expires_at.isoformat(),
        },
    )
    return MintedInvite(code=code, invite=invite)


def _record_failed_attempt(paths: AgentAccessPaths, invites: list[AgentInvite], invite: AgentInvite) -> None:
    invite.failed_attempts += 1
    if invite.failed_attempts >= INVITE_MAX_FAILED_ATTEMPTS:
        remaining = [entry for entry in invites if entry is not invite]
        write_agent_access_event(
            paths.events_dir, "invite_burned", {"invite_id": invite.invite_id, "granter": invite.granter}
        )
    else:
        remaining = invites
    _write_invites(paths, remaining)


def join_proof_message(audience: str, raw_code: str, fingerprint: str, created_at: int) -> bytes:
    """The bytes a join's proof signs (see ``JOIN_PROOF_CONTEXT``).

    The code is hashed as the join sent it, so neither side has to agree on how a code is normalized, and no field
    can hold a line break: the audience is an origin and the others are a hex digest, a fingerprint and a number.
    """
    code_sha256 = hashlib.sha256(raw_code.encode("utf-8")).hexdigest()
    return "\n".join([JOIN_PROOF_CONTEXT, audience, code_sha256, fingerprint, str(created_at)]).encode("utf-8")


def _read_join_proof(raw_proof: object) -> tuple[bytes, int] | None:
    """``(signature, signing time)`` of a proof as a join carries it, or None when it is not one."""
    if not is_json_object(raw_proof):
        return None
    raw_signature, created_at = raw_proof.get("signature"), raw_proof.get("created_at")
    if not isinstance(raw_signature, str) or not isinstance(created_at, int) or isinstance(created_at, bool):
        return None
    try:
        signature = base64.b64decode(raw_signature, validate=True)
    except (binascii.Error, ValueError):
        return None
    return (signature, created_at) if len(signature) == _ED25519_SIGNATURE_LENGTH else None


def _require_proof_of_key(
    raw_proof: object,
    audience: str,
    raw_code: str,
    public_key: str,
    fingerprint: str,
    invite: AgentInvite,
    now: datetime,
) -> None:
    """Refuse a join that does not prove it holds the private half of the key it presents.

    The invite code is the challenge: it is the workspace's own secret and joins once, so a signature over it,
    this workspace's address and the key's fingerprint was made for this join by whoever holds the key. The
    audience is what stops another workspace, handed this code, from passing an agent's signature on to here.
    """
    proof = _read_join_proof(raw_proof)
    if proof is None or not is_signed_by_key(
        public_key, join_proof_message(audience, raw_code, fingerprint, proof[1]), proof[0]
    ):
        raise JoinRefusedError(
            f"this join does not prove that it holds the key it presents: its proof must be signed by that key, for "
            f"{audience} and for this code.",
            403,
            is_counted_against_invite=True,
            is_helper_reinstall_advised=True,
        )
    try:
        signed_at = datetime.fromtimestamp(proof[1], tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        signed_at = None
    earliest, latest = invite.created_at - JOIN_PROOF_CLOCK_ALLOWANCE, now + JOIN_PROOF_CLOCK_ALLOWANCE
    if signed_at is None or not earliest <= signed_at <= latest:
        # The key is the caller's own, so this is a clock that is wrong and not an attempt on the code.
        raise JoinRefusedError(
            f"this join says it was signed at {proof[1]} seconds since the epoch, which is outside the life of its "
            f"code as this workspace's clock has it (now {int(now.timestamp())}); check your machine's clock and "
            "join again with the same code",
            403,
        )


def join(
    paths: AgentAccessPaths,
    raw_code: str,
    raw_public_key: str,
    raw_name: str,
    raw_proof: object,
    audience: str,
    now: datetime,
) -> JoinedAgent:
    """Consume ``raw_code`` for the key and name an agent presents; the grant and its token come back.

    ``raw_proof`` must show that the caller holds the private half of the key, for ``audience`` (this workspace's
    auth origin) and this code; it is checked before the invite is consumed or any grant is read.

    A key that already holds a grant re-joins, and the invite is merged into that
    grant, so a join never takes access away: the scope becomes the two scopes
    together (the whole workspace when either is), the expiry the later of the
    two (none when either has none), and a fresh token replaces the old one.
    The agent id, the name and the granter stay the grant's own. Raises
    JoinRefusedError (with the HTTP status) for every refusal.
    """
    name = sanitize_agent_name(raw_name)
    if not name:
        raise JoinRefusedError(
            "name must contain at least one printable character", 400, is_counted_against_invite=True
        )
    try:
        public_key, fingerprint = canonical_public_key_line(raw_public_key)
    except AgentKeyError as exc:
        raise JoinRefusedError(str(exc), 400, is_counted_against_invite=True) from exc
    if raw_proof is None:
        # A helper from before joins were signed sends none. Its user did nothing to the code, which stays whole
        # for the join the current helper will make.
        raise JoinRefusedError(
            "this join carries no proof that it holds the key it presents, which this workspace requires; the "
            "helper that sent it is from before joins were signed.",
            400,
            is_helper_reinstall_advised=True,
        )

    with locked_agent_access(paths.grants_path):
        invites = prune_expired_invites(load_agent_invites(paths.invites_path), now)
        invite = find_invite_by_code(invites, raw_code)
        if invite is None:
            # Unknown and expired codes read the same, and a wrong guess against
            # a live code is what burns it; nothing to burn here.
            raise JoinRefusedError("this code is not valid or has expired", 403)
        _require_proof_of_key(raw_proof, audience, raw_code, public_key, fingerprint, invite, now)
        grants, expired_grants = _split_expired(load_agent_grants(paths.grants_path), now)
        token = mint_admission_token()
        existing = next((grant for grant in grants if grant.fingerprint == fingerprint), None)
        if existing is None:
            grant = AgentGrant(
                agent_id=mint_agent_id(),
                name=name,
                public_key=public_key,
                fingerprint=fingerprint,
                token_sha256=hash_admission_token(token),
                scope=invite.scope,
                granter=invite.granter,
                created_at=now,
                expires_at=invite.grant_expires_at,
            )
            grants.append(grant)
        else:
            grant = AgentGrant(
                agent_id=existing.agent_id,
                name=existing.name,
                public_key=public_key,
                fingerprint=fingerprint,
                token_sha256=hash_admission_token(token),
                scope=merge_scopes(existing.scope, invite.scope),
                granter=existing.granter,
                created_at=existing.created_at,
                expires_at=later_expiry(existing.expires_at, invite.grant_expires_at),
            )
            grants = [grant if entry.agent_id == existing.agent_id else entry for entry in grants]
        _write_grants(paths, grants)
        _write_invites(paths, [entry for entry in invites if entry is not invite])
    _record_expired(paths, expired_grants)
    write_agent_access_event(
        paths.events_dir,
        "joined",
        {
            "agent_id": grant.agent_id,
            "name": grant.name,
            "fingerprint": grant.fingerprint,
            "scope": grant.scope,
            "granter": grant.granter,
            "is_rejoin": existing is not None,
            "invite_id": invite.invite_id,
            "invite_scope": invite.scope,
            "invite_granter": invite.granter,
        },
    )
    return JoinedAgent(grant=grant, token=token, is_rejoin=existing is not None)


def count_failed_join(paths: AgentAccessPaths, raw_code: str, now: datetime) -> None:
    """Record a failed attempt against a live invite (a wrong key, proof or name after a valid code), burning it at
    the cap."""
    with locked_agent_access(paths.grants_path):
        invites = prune_expired_invites(load_agent_invites(paths.invites_path), now)
        invite = find_invite_by_code(invites, raw_code)
        if invite is not None:
            _record_failed_attempt(paths, invites, invite)


def revoke(
    paths: AgentAccessPaths,
    agent_id: str,
    revoker: str,
    is_owner: bool,
    now: datetime,
    via: str,
) -> AgentGrant:
    """Remove one grant; the owner may revoke any, a granter their own.

    ``revoker`` and ``is_owner`` are what the caller asserts and ``via`` which
    surface asserted them (see ``mint_invite``). Raises RevokeRefusedError when
    no such grant exists or the caller may not revoke it.
    """
    with locked_agent_access(paths.grants_path):
        grants, expired_grants = _split_expired(load_agent_grants(paths.grants_path), now)
        grant = next((entry for entry in grants if entry.agent_id == agent_id), None)
        if grant is None:
            raise RevokeRefusedError(f"no agent {agent_id}")
        if not is_owner and grant.granter != revoker:
            raise RevokeRefusedError(f"agent {agent_id} was not granted by you")
        _write_grants(paths, [entry for entry in grants if entry.agent_id != agent_id])
    _record_expired(paths, expired_grants)
    write_agent_access_event(
        paths.events_dir,
        "revoked",
        {
            "agent_id": grant.agent_id,
            "name": grant.name,
            "revoker": revoker,
            "via": via,
        },
    )
    return grant


def edit_grant_apps(
    paths: AgentAccessPaths,
    agent_id: str,
    add_apps: Sequence[str],
    remove_apps: Sequence[str],
    grantable_service_names: Sequence[str],
    editor: str,
    is_owner: bool,
    now: datetime,
    via: str,
) -> EditedGrant:
    """Add apps to and remove apps from one grant of named apps; the owner may edit any, a granter their own.

    Removing the last app removes the grant, which is recorded as a revoke. A
    grant of the whole workspace is not edited (it can only be revoked), and
    nothing here makes a grant one of the whole workspace: that takes a join
    with a workspace invite. An added app must be grantable; a removed one need
    not be registered any more, and one the grant does not hold is ignored; a
    change that leaves the grant as it was writes and records nothing.
    ``editor`` and ``is_owner`` are what the caller asserts and ``via`` which
    surface asserted them (see ``mint_invite``). Raises GrantEditRefusedError.
    """
    added, removed = sorted(set(add_apps)), sorted(set(remove_apps))
    if not added and not removed:
        raise GrantEditRefusedError("name at least one app to add or remove", 400)
    in_both = sorted(set(added) & set(removed))
    if in_both:
        raise GrantEditRefusedError(f"cannot both add and remove: {', '.join(in_both)}", 400)
    not_grantable = [name for name in added if name not in grantable_service_names]
    if not_grantable:
        raise GrantEditRefusedError(f"not a grantable app: {', '.join(not_grantable)}", 400)
    with locked_agent_access(paths.grants_path):
        grants, expired_grants = _split_expired(load_agent_grants(paths.grants_path), now)
        grant = next((entry for entry in grants if entry.agent_id == agent_id), None)
        if grant is None:
            raise GrantEditRefusedError(f"no agent {agent_id}", 404)
        if not is_owner and grant.granter != editor:
            raise GrantEditRefusedError(f"agent {agent_id} was not granted by you", 404)
        if grant.is_workspace_scope:
            raise GrantEditRefusedError(
                f"agent {agent_id} has access to the whole workspace, which can only be removed", 409
            )
        app_names = sorted((set(grant.app_names) | set(added)) - set(removed))
        if app_names == grant.app_names:
            return EditedGrant(agent_id=grant.agent_id, grant=grant)
        if app_names:
            edited: AgentGrant | None = AgentGrant(
                agent_id=grant.agent_id,
                name=grant.name,
                public_key=grant.public_key,
                fingerprint=grant.fingerprint,
                token_sha256=grant.token_sha256,
                scope=app_names,
                granter=grant.granter,
                created_at=grant.created_at,
                expires_at=grant.expires_at,
            )
            _write_grants(paths, [edited if entry.agent_id == agent_id else entry for entry in grants])
        else:
            edited = None
            _write_grants(paths, [entry for entry in grants if entry.agent_id != agent_id])
    _record_expired(paths, expired_grants)
    if edited is None:
        write_agent_access_event(
            paths.events_dir,
            "revoked",
            {
                "agent_id": grant.agent_id,
                "name": grant.name,
                "revoker": editor,
                "via": via,
                "reason": "last_app_removed",
            },
        )
    else:
        write_agent_access_event(
            paths.events_dir,
            "apps_changed",
            {
                "agent_id": grant.agent_id,
                "name": grant.name,
                "editor": editor,
                "via": via,
                "scope": edited.scope,
                "previous_scope": grant.scope,
            },
        )
    return EditedGrant(agent_id=grant.agent_id, grant=edited)


def list_invites(paths: AgentAccessPaths, now: datetime) -> list[AgentInvite]:
    """Every invite still waiting to be joined with. Raises AgentGrantsError on a malformed file."""
    return prune_expired_invites(load_agent_invites(paths.invites_path), now)


def visible_invites(invites: list[AgentInvite], viewer: str, is_owner: bool) -> list[AgentInvite]:
    """The invites a viewer may see: all of them for the owner, the ones they minted for anyone else."""
    if is_owner:
        return invites
    return [invite for invite in invites if invite.granter == viewer]


def cancel_invite(
    paths: AgentAccessPaths,
    invite_id: str,
    canceller: str,
    is_owner: bool,
    now: datetime,
    via: str,
) -> AgentInvite:
    """Remove one waiting invite, so its code no longer joins; the owner may cancel any, an inviter their own.

    ``canceller`` and ``is_owner`` are what the caller asserts and ``via`` which
    surface asserted them (see ``mint_invite``). Raises InviteCancelRefusedError
    when no such invite waits (it was used, expired, or cancelled already) or
    the caller may not cancel it.
    """
    with locked_agent_access(paths.grants_path):
        invites = prune_expired_invites(load_agent_invites(paths.invites_path), now)
        invite = next((entry for entry in invites if entry.invite_id == invite_id), None)
        if invite is None:
            raise InviteCancelRefusedError(f"no invite {invite_id} is waiting")
        if not is_owner and invite.granter != canceller:
            raise InviteCancelRefusedError(f"invite {invite_id} was not made by you")
        _write_invites(paths, [entry for entry in invites if entry is not invite])
    write_agent_access_event(
        paths.events_dir,
        "invite_cancelled",
        {
            "invite_id": invite.invite_id,
            "granter": invite.granter,
            "canceller": canceller,
            "via": via,
            "scope": invite.scope,
        },
    )
    return invite


class LastSeenStore:
    """When each agent last made a request, written at most once every ten seconds per agent."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._written_at_by_agent_id: dict[str, float] = {}
        self._lock = threading.Lock()

    def read_all(self) -> dict[str, str]:
        """The map from agent id to last-seen time; an absent file is empty, an unreadable one is logged and read as empty."""
        try:
            raw = json.loads(self._path.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            log(f"Could not read the last-seen times at {self._path}: {exc}")
            return {}
        if not is_json_object(raw):
            log(f"The last-seen times at {self._path} are not a JSON object; reading them as empty")
            return {}
        return {agent_id: value for agent_id, value in raw.items() if isinstance(value, str)}

    def touch(self, agent_id: str, now: datetime, now_monotonic: float) -> None:
        with self._lock:
            last_written = self._written_at_by_agent_id.get(agent_id)
            if last_written is not None and now_monotonic - last_written < _LAST_SEEN_THROTTLE_SECONDS:
                return
            self._written_at_by_agent_id[agent_id] = now_monotonic
            document = self.read_all()
            document[agent_id] = now.isoformat()
            try:
                write_text_atomic(self._path, json.dumps(document), 0o644)
            except OSError as exc:
                log(f"Could not record last-seen for {agent_id}: {exc}")


def visible_grants(grants: list[AgentGrant], viewer: str, is_owner: bool) -> list[AgentGrant]:
    """The grants a viewer may see: all of them for the owner, the ones they granted for anyone else."""
    if is_owner:
        return grants
    return [grant for grant in grants if grant.granter == viewer]


def describe_grant(grant: AgentGrant, last_seen_at: str | None) -> dict[str, object]:
    """The grant as the routes and the CLI report it (never the token hash or the key material)."""
    return {
        "agent_id": grant.agent_id,
        "name": grant.name,
        "fingerprint": grant.fingerprint,
        "scope": grant.scope,
        "granter": grant.granter,
        "created_at": grant.created_at.isoformat(),
        "expires_at": None if grant.expires_at is None else grant.expires_at.isoformat(),
        "last_seen_at": last_seen_at,
    }


def describe_grants(grants: Sequence[AgentGrant], last_seen: dict[str, str]) -> dict[str, object]:
    """The grant list as the route and the CLI answer it, with what this template's agent access can do."""
    return {
        "agents": [describe_grant(grant, last_seen.get(grant.agent_id)) for grant in grants],
        "operations": list(AGENT_ACCESS_OPERATIONS),
    }


def describe_invite(invite: AgentInvite) -> dict[str, object]:
    """A waiting invite as the routes and the CLI report it (never its code, which is stored only hashed)."""
    return {
        "invite_id": invite.invite_id,
        "scope": invite.scope,
        "granter": invite.granter,
        "name_hint": invite.name_hint,
        "created_at": invite.created_at.isoformat(),
        "expires_at": invite.expires_at.isoformat(),
        "grant_expires_at": None if invite.grant_expires_at is None else invite.grant_expires_at.isoformat(),
    }
