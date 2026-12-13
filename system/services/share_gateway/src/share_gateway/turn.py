"""The relay (TURN) credential the gateway brokers for the Screen (specs/turn-relay/spec.md section 7).

Minted from the connector's ``GET /turn/ice-servers`` with the share's relay token only when the
Screen service asks for relay servers (the loopback ``GET /connect-info?relay=1``) and no credential
with enough life left is held: never at stack start and never on a timer, so a share nobody views
through a relay asks the connector for nothing. The credential is held in memory only and reused
until half its life has passed. A viewer reads ICE servers only when it builds a peer or restarts
ICE, and asks for them again each time, so a credential that is replaced while a stream runs would
reach nobody: there is no background refresh.

A refusal (plan, quota, rate limit), an unreachable connector or a credential that arrives already
expired leaves the share up: relay is an enhancement of the stream, never a precondition of sharing.
After one, the connector is not asked again for five minutes however many viewers ask; a credential
already held keeps being served until it expires.
"""

import threading
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import httpx
from share_grants.json_values import is_json_object

from share_gateway.log import log as _log

# One mint is one round trip to the connector, which asks Cloudflare: about a second, 1.4 at the 95th percentile.
# A relay request waits for the mint, and the Screen service waits eight seconds for the gateway's answer to one
# (``ICE_SERVERS_TIMEOUT_SECONDS`` in its ``brokers.py``), so the two waits together stay under that. They are
# httpx's limits on connecting and on each wait for the answer, not a deadline on the whole mint: a connector slow
# in every phase can outlast the Screen service, which then answers that viewer without relay servers while the
# mint ends on its own and serves the next request.
MINT_CONNECT_TIMEOUT_SECONDS = 2.0
MINT_ANSWER_TIMEOUT_SECONDS = 5.0
MINT_TIMEOUT_SECONDS = MINT_CONNECT_TIMEOUT_SECONDS + MINT_ANSWER_TIMEOUT_SECONDS
# How long a refusal or an unreachable connector is believed before the next attempt.
REFUSAL_RETRY_INTERVAL = timedelta(minutes=5)
# The TTL the connector mints with; the lifetime assumed when an answer carries no usable expiry.
DEFAULT_CREDENTIAL_LIFETIME = timedelta(hours=1)


class TurnCredential:
    """One answer of ``GET /turn/ice-servers``: the ICE servers as given and when they stop working."""

    def __init__(self, ice_servers: list[object], fetched_at: datetime, expires_at: datetime) -> None:
        self.ice_servers = ice_servers
        self.fetched_at = fetched_at
        self.expires_at = expires_at

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TurnCredential):
            return NotImplemented
        return vars(self) == vars(other)

    @property
    def reuse_until(self) -> datetime:
        """Half life: a relay request after this mints a fresh credential, so the one a viewer is handed always
        has at least half its life left."""
        return self.fetched_at + (self.expires_at - self.fetched_at) / 2


def _parse_expiry(raw: object, fetched_at: datetime) -> datetime:
    if isinstance(raw, str) and raw:
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
        if parsed is not None:
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    return fetched_at + DEFAULT_CREDENTIAL_LIFETIME


def parse_ice_servers_answer(body: object, fetched_at: datetime) -> TurnCredential | None:
    """The credential a 200 answer carries; None when the body is not the ``{"ice_servers", "expires_at"}`` shape."""
    if not is_json_object(body):
        return None
    ice_servers = body.get("ice_servers")
    if not isinstance(ice_servers, list):
        return None
    return TurnCredential(
        ice_servers=[server for server in ice_servers if is_json_object(server)],
        fetched_at=fetched_at,
        expires_at=_parse_expiry(body.get("expires_at"), fetched_at),
    )


def fetch_turn_credential(connector_url: str, relay_token: str, now: datetime) -> TurnCredential | None:
    """One mint through the connector; None (logged) on a refusal, a transport failure or an unreadable answer."""
    try:
        response = httpx.get(
            f"{connector_url}/turn/ice-servers",
            headers={"Authorization": f"Bearer {relay_token}"},
            timeout=httpx.Timeout(MINT_ANSWER_TIMEOUT_SECONDS, connect=MINT_CONNECT_TIMEOUT_SECONDS),
        )
    except httpx.HTTPError as exc:
        _log(f"TURN credential fetch failed: {exc}")
        return None
    if response.status_code != 200:
        _log(f"TURN credential refused ({response.status_code}): {response.text[:200]}")
        return None
    try:
        body = response.json()
    except ValueError:
        _log("TURN credential fetch returned non-JSON")
        return None
    credential = parse_ice_servers_answer(body, now)
    if credential is None:
        _log(f"TURN credential fetch returned an unreadable answer: {str(body)[:200]}")
    return credential


class TurnCredentialCache:
    """The one credential the gateway holds for a share: minted when a relay request finds none with enough life
    left, reused until half its life has passed, and never written to disk.

    It outlives the share's stack, so neither the credential nor the wait after a refusal is lost when the stack
    is rebuilt.
    """

    def __init__(
        self,
        connector_url: str,
        relay_token: str,
        fetch: Callable[[str, str, datetime], TurnCredential | None] = fetch_turn_credential,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._connector_url = connector_url
        self._relay_token = relay_token
        self._fetch = fetch
        self._now = now
        # Held across a mint, so relay requests that arrive during one wait for its answer rather than ask again.
        self._lock = threading.Lock()
        self.credential: TurnCredential | None = None
        self.next_attempt_at: datetime | None = None

    def is_for(self, connector_url: str, relay_token: str) -> bool:
        """Whether this cache mints for the share these name."""
        return (self._connector_url, self._relay_token) == (connector_url, relay_token)

    def ice_servers_for_relay(self) -> list[object]:
        """What a relay request of the Screen service is told: the held credential's servers while it is valid,
        minted first when none with enough life left is held and no refusal is being waited out; else none."""
        with self._lock:
            now = self._now()
            if self._is_mint_due(now):
                self._mint(now)
            credential = self.credential
        if credential is None or self._now() >= credential.expires_at:
            return []
        return list(credential.ice_servers)

    def _is_mint_due(self, now: datetime) -> bool:
        if self.next_attempt_at is not None and now < self.next_attempt_at:
            return False
        return self.credential is None or now >= self.credential.reuse_until

    def _mint(self, now: datetime) -> None:
        fetched = self._fetch(self._connector_url, self._relay_token, now)
        if fetched is not None and now >= fetched.expires_at:
            # This workspace's clock is ahead of the connector's by the credential's whole life: it could be
            # handed to no viewer, and another mint would arrive just as expired.
            _log(f"TURN credential arrived already expired (at {fetched.expires_at.isoformat()}); not using it")
            fetched = None
        if fetched is not None:
            self.credential = fetched
            self.next_attempt_at = None
            _log(f"TURN credential minted for a relay request; it expires at {fetched.expires_at.isoformat()}")
            return
        self.next_attempt_at = now + REFUSAL_RETRY_INTERVAL
        if self.credential is not None and now >= self.credential.expires_at:
            self.credential = None
