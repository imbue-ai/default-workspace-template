"""Lanes: the (AI provider + harness) pairings a user can sign in to, and how each signs in.

Which lanes there are, and each one's provider, harness and key providers, is the
``ai_integration`` library's data (``account_types``); this module adds how each signs in.

The UI calls these "providers". Internally they are lanes, because "provider" is already
three other things in this tree -- a compute provider in mngr, an AI vendor, and one of pi's
own provider ids -- and because a lane is what a chat picks and then stays in.

Several lanes can share a harness: Opencode Go and bring-your-own-key both run on pi. So a
lane is not a harness with a nicer name; it is a *destination*, and the harness is how you
get there.

Each lane lists its sign-in methods, primary first. That mirrors what the Claude modal
already does -- one recommended path with the alternates behind a disclosure -- generalised
so every lane can have its own alternates.

Every value in the table below was measured against the real CLIs, not read off
documentation, which was wrong about several of them.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final
from typing import assert_never

from ai_integration.account_types import ACCOUNT_TYPES
from ai_integration.account_types import ACCOUNT_TYPES_BY_ID
from ai_integration.account_types import HARNESS_LABELS
from ai_integration.account_types import KeyProvider
from workspace_layout.primitives import ProviderCredentialKind

from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.pty_auth import DEFAULT_PTY_COLUMNS
from imbue.imbue_common.frozen_model import FrozenModel


class LaneNotFoundError(LookupError):
    """No such lane, or no such method on it.

    LookupError rather than KeyError: `KeyError.__str__` is `repr(args[0])`, so a message
    written for a person came back through the 404 body wrapped in its own quotes --
    `"'no such lane: bogus'"`. Nothing that formats one of these should have to know that.
    """


class DrainUntil(StrEnum):
    """When to stop reading the PTY while hunting for a scraped value.

    The two real cases differ: a URL is drained until it can be extracted (the CLI keeps
    animating afterwards, so there is no quiet gap to wait for), while a minted token is
    drained to process exit because the CLI prints it and leaves.
    """

    VALUE_EXTRACTABLE = "value_extractable"
    EOF = "eof"


class PasteSink(StrEnum):
    """Where a pasted credential is written. Each is a different mechanism, not a format."""

    # The `env` block of the account's settings.json.
    CLAUDE_ENV = "claude_env"
    # A 0600 JSON map keyed by pi's provider id.
    PI_AUTH_JSON = "pi_auth_json"
    # codex's own 0600 auth.json, holding a raw key in API-key mode.
    CODEX_AUTH_JSON = "codex_auth_json"
    # A 0600 file holding a Gemini API key, which whatever starts agy on the account exports to it.
    AGY_GEMINI_KEY_FILE = "agy_gemini_key_file"


class Scrape(FrozenModel):
    """How to recover one value from a rendered PTY screen.

    Three patterns, not one, because they do genuinely different jobs: `trigger` is loose
    and only wakes `pexpect.expect` (it can match mid-render-frame, so what it matched is
    often a fragment); `strict` defines where the real value starts; `continuation` is the
    charset that decides whether the next screen row is more of the same value or something
    else entirely.

    Patterns are strings rather than compiled objects because the model forbids arbitrary
    types; `re` caches compilation, so resolving them at use costs nothing.
    """

    trigger: str
    strict: str
    continuation: str
    # A shorter extraction is a wrapped fragment, not the value -- keep draining. Only the
    # setup-token path needs this (real tokens are ~110 chars).
    min_length: int | None = None
    drain_until: DrainUntil = DrainUntil.VALUE_EXTRACTABLE


class PtyMethod(FrozenModel):
    """A sign-in driven by typing at a CLI on a pseudo-terminal."""

    id: str
    label: str
    description: str
    # What the sign-in leaves the account holding, for the shell's activity log.
    credential_kind: ProviderCredentialKind

    argv: tuple[str, ...] = ()
    # A pattern the screen MUST match before any key is sent. Without it a keystroke script
    # is blind: a reordered menu row or a first-run consent screen would make the same keys
    # select a different login method, no failure pattern would fire, and the user would be
    # silently signed in the wrong way.
    expect_before_keys: str | None = None
    settle_s: float = 3.0
    # Sent ONE AT A TIME with a gap. A burst is read as a paste by an Ink input, and a later
    # key can land on a screen that has not rendered yet.
    keys: tuple[str, ...] = ()
    key_gap_s: float = 0.6
    pty_columns: int = DEFAULT_PTY_COLUMNS

    scrape: Scrape
    # None for a CLI that prints no success line, which falls back to the probe.
    success: str | None = None
    # (pattern, user-facing copy). "{1}" interpolates the pattern's first group, so a CLI
    # that explains itself can have its own words shown.
    failures: tuple[tuple[str, str], ...] = ()

    # For the one method where the PTY output IS the credential rather than a step toward
    # it: `claude setup-token` prints the token it just minted.
    result_scrape: Scrape | None = None
    result_sink: PasteSink | None = None

    # Ink's synchronized-update marker. None means the CLI emits no frame boundaries, so
    # the replay collapses to a single final-screen snapshot -- a real loss of the
    # longest-wins protection, safe only when an OSC 8 hyperlink carries the value anyway.
    frame_marker: str | None = "\x1b[?2026l"
    scrape_timeout_s: float = 30.0
    # A wall clock for the whole flow. Nothing else bounds it: the machinery only advances
    # when a client polls, so a closed tab would otherwise leave a CLI waiting forever.
    flow_deadline_s: float = 900.0
    # The CLI opens its sign-in page through `$BROWSER` and listens for the provider's loopback
    # callback itself, so the minds desktop app can open the page and relay the callback here.
    relays_browser_sign_in: bool = False
    # Whether the page hands the user a code to paste back into the CLI. A CLI that asks its provider
    # whether the page was approved takes none, and finishes on its own.
    is_code_pasted_back: bool = True


class PasteMethod(FrozenModel):
    """A sign-in that is a file write. No terminal, no scraping, no keystrokes."""

    id: str
    label: str
    description: str
    sink: PasteSink
    # Where to go to get a key in the first place. A lane whose provider you have to subscribe
    # to before a key exists needs this; one you already have an account with does not.
    signup_url: str = ""
    # What a key looks like, for the paste field of a lane without key providers (each of those
    # carries its own hint).
    key_hint: str = ""
    # As on `PtyMethod`, and for the same reason: nothing else bounds a flow, and the service
    # is single-flight, so an abandoned one is in the way of the next. Shorter than a browser
    # method's, because there is no round trip to wait out -- the field is already on screen.
    flow_deadline_s: float = 600.0


class CodexLogin(StrEnum):
    """Which ChatGPT login an app-server sign-in runs."""

    # A page to open in a browser; codex listens for its loopback callback, which only a relay
    # from the user's own machine can reach.
    BROWSER = "browser"
    # A page and a one-time code to type into it; works from any device.
    DEVICE = "device"


class AppServerMethod(FrozenModel):
    """A ChatGPT sign-in driven through a short-lived `codex app-server`'s login RPCs."""

    id: str
    label: str
    description: str
    login: CodexLogin
    # Markdown shown while the sign-in waits on the browser, for an account setting it needs.
    note: str = ""
    # As on `PtyMethod`: nothing else bounds a flow the user may walk away from.
    flow_deadline_s: float = 900.0


SignInMethod = PtyMethod | PasteMethod | AppServerMethod


def method_credential_kind(method: SignInMethod) -> ProviderCredentialKind:
    """What a sign-in by ``method`` leaves the account holding: a pasted key is an API key and a ChatGPT login a
    subscription's; a terminal sign-in says for itself. A claude paste is refined by what was pasted
    (``auth_flows.claude_env_credential_kind``)."""
    match method:
        case PtyMethod():
            return method.credential_kind
        case PasteMethod():
            return ProviderCredentialKind.API_KEY
        case AppServerMethod():
            return ProviderCredentialKind.SUBSCRIPTION
        case _ as unreachable:
            assert_never(unreachable)


class Lane(FrozenModel):
    id: str
    provider_name: str
    subtitle: str
    harness: HarnessType
    # Primary first; the rest render under "Other ways to sign in".
    methods: tuple[SignInMethod, ...]
    # Only the bring-your-own-key lane populates this.
    key_providers: tuple[KeyProvider, ...] = ()


def _lane(lane_id: str, subtitle: str, methods: tuple[SignInMethod, ...]) -> Lane:
    """The library's account type ``lane_id``, with the chooser's subtitle and ways to sign in."""
    account_type = ACCOUNT_TYPES_BY_ID[lane_id]
    return Lane(
        id=account_type.id,
        provider_name=account_type.provider_name,
        subtitle=subtitle,
        harness=HarnessType(account_type.harness),
        methods=methods,
        key_providers=account_type.key_providers,
    )


# The harness name shown in parentheses after a provider.
HARNESS_LABEL: Final[dict[HarnessType, str]] = {
    **{HarnessType(harness): label for harness, label in HARNESS_LABELS.items()},
    HarnessType.OPENCODE: "OpenCode",
    HarnessType.SEED: "Imbue Studio",
    HarnessType.ROOM: "Chat room",
}

# claude
# The one CLI with real one-shot auth subcommands, which is why its flows were the first to
# work and why the rest of this file is shaped the way it is.

_CLAUDE_URL_CHARSET: Final = r"[A-Za-z0-9%&=?_.~/:+#-]"
_CLAUDE_URL_SCRAPE = Scrape(
    trigger=r"https://\S*oauth/authorize\S*",
    strict=rf"https://{_CLAUDE_URL_CHARSET}*oauth/authorize{_CLAUDE_URL_CHARSET}*",
    continuation=rf"^{_CLAUDE_URL_CHARSET}+$",
)
_CLAUDE_TOKEN_SCRAPE = Scrape(
    trigger=r"sk-ant-oat01-[A-Za-z0-9_-]+",
    strict=r"sk-ant-oat01-[A-Za-z0-9_-]*",
    continuation=r"^[A-Za-z0-9_-]+$",
    min_length=60,
    drain_until=DrainUntil.EOF,
)
# An OAuth error parks the CLI on a retry prompt and needs a restart. A login failure names its
# cause: the two the browser can cause get words a user can act on (the callback came back with no
# code when access was denied; Anthropic refused a code that was used or had expired), and any
# other is echoed.
_CLAUDE_FAILURES: Final = (
    (r"OAuth error", "Anthropic rejected the code. Start over to get a fresh link."),
    (r"Login failed: No authorization code received", "Access wasn't approved on Claude's page."),
    (
        r"Login failed: Request failed with status code 4\d\d",
        "Anthropic didn't accept that sign-in. Start over to get a fresh link.",
    ),
    (r"Login failed: ?([^\r\n]*)", "{1}"),
)

LANE_ANTHROPIC = _lane(
    "anthropic",
    # Every row carries a subtitle, and what it says is what you GET: a subscription you may
    # already pay for, a free tier, a price, a scope. The provider name alone does not tell
    # someone deciding between these whether their existing plan is usable here.
    subtitle="Use your Claude Pro or Max subscription, or pay per token.",
    methods=(
        PtyMethod(
            id="subscription",
            label="Continue with Claude subscription",
            description="Sign in with your Claude Pro or Max account.",
            credential_kind=ProviderCredentialKind.SUBSCRIPTION,
            argv=("auth", "login", "--claudeai"),
            scrape=_CLAUDE_URL_SCRAPE,
            success=r"Login successful",
            failures=_CLAUDE_FAILURES,
            relays_browser_sign_in=True,
        ),
        PasteMethod(
            id="api_key",
            label="Use an API key",
            description="Paste a raw sk-ant-... API key.",
            sink=PasteSink.CLAUDE_ENV,
            key_hint="sk-ant-...",
        ),
        PtyMethod(
            id="setup_token",
            label="Get a long-lived token",
            description="Mint a 1-year subscription token.",
            credential_kind=ProviderCredentialKind.SUBSCRIPTION,
            argv=("setup-token",),
            scrape=_CLAUDE_URL_SCRAPE,
            failures=_CLAUDE_FAILURES,
            result_scrape=_CLAUDE_TOKEN_SCRAPE,
            result_sink=PasteSink.CLAUDE_ENV,
        ),
        PtyMethod(
            id="console",
            label="Anthropic Console (API billing)",
            description="Sign in with a Console account to pay per token.",
            credential_kind=ProviderCredentialKind.API_KEY,
            argv=("auth", "login", "--console"),
            scrape=_CLAUDE_URL_SCRAPE,
            success=r"Login successful",
            failures=_CLAUDE_FAILURES,
            relays_browser_sign_in=True,
        ),
    ),
)

# codex
# Both ChatGPT logins run through a short-lived `codex app-server`, which reports completion as a
# notification. The browser login is the primary one and needs the minds desktop app to relay its
# loopback callback; the device login works anywhere, which is why it stays. Pasting a key skips
# all of that -- it is a plain file write.

LANE_OPENAI = _lane(
    "openai",
    subtitle="Use your ChatGPT Plus or Pro subscription, or pay per token.",
    methods=(
        AppServerMethod(
            id="chatgpt",
            label="Use your ChatGPT plan (runs on Codex)",
            description="Sign in with your ChatGPT account in your browser.",
            login=CodexLogin.BROWSER,
        ),
        AppServerMethod(
            id="device",
            label="ChatGPT with a code",
            description="Enter a one-time code on another device.",
            login=CodexLogin.DEVICE,
        ),
        PasteMethod(
            id="api_key",
            label="Use an API key",
            description="Paste a raw sk-... API key.",
            sink=PasteSink.CODEX_AUTH_JSON,
            key_hint="sk-...",
        ),
    ),
)

# antigravity
# No auth subcommand at all: bare `agy` prompts on first launch. The menu is a blind
# keystroke script, which is exactly why `expect_before_keys` exists. That menu offers no API
# key: agy takes one only from its environment, so pasting a key is a file write of ours.

_AGY_URL_CHARSET: Final = r"[A-Za-z0-9%&=?_.~/:+#-]"
_AGY_URL_SCRAPE = Scrape(
    trigger=r"https://accounts\.google\.com/o/oauth2/auth\S*",
    strict=rf"https://accounts\.google\.com/o/oauth2/auth{_AGY_URL_CHARSET}*",
    continuation=rf"^{_AGY_URL_CHARSET}+$",
    # The real URL is ~700 characters. Without a floor the strict pattern happily matches
    # the first row of a wrapped one -- which is a valid-looking URL missing response_type,
    # so Google answers 401 rather than anything that reads as truncation.
    min_length=400,
)
_AGY_FAILURES: Final = ((r"Got an error: ([^\r\n]*)", "{1}"),)
_AGY_MENU = r"Select login method:"
_AGY_PTY_COLUMNS: Final = 1000

LANE_GOOGLE = _lane(
    "google",
    subtitle="Use your Google AI subscription. All Google accounts have some limited free usage.",
    methods=(
        PtyMethod(
            id="oauth",
            label="Continue with Google",
            description="Sign in with your Google account.",
            credential_kind=ProviderCredentialKind.SUBSCRIPTION,
            expect_before_keys=_AGY_MENU,
            # The cursor already sits on "1. Google OAuth", so Enter selects it.
            keys=("\r",),
            pty_columns=_AGY_PTY_COLUMNS,
            scrape=_AGY_URL_SCRAPE,
            failures=_AGY_FAILURES,
            # agy drops straight into its chat TUI on success and prints no success line.
            frame_marker=None,
        ),
        PtyMethod(
            id="gcloud",
            label="Use a Google Cloud project",
            description="Sign in through a Google Cloud project instead.",
            credential_kind=ProviderCredentialKind.UNKNOWN,
            expect_before_keys=_AGY_MENU,
            # Down to "2. Use a Google Cloud project", Enter, then Enter again on the
            # "Continue with Google Cloud" row of the second menu. Measured against the
            # real CLI: the menu says "Use arrow keys to navigate, Enter to select" and
            # typing the row's digit does nothing, so this cannot be shortened to ("2",).
            keys=("\x1b[B", "\r", "\r"),
            pty_columns=_AGY_PTY_COLUMNS,
            scrape=_AGY_URL_SCRAPE,
            failures=_AGY_FAILURES,
            frame_marker=None,
        ),
        PasteMethod(
            id="api_key",
            label="Use an API key",
            description="Paste a Gemini API key (AIza... or AQ...) to pay per token.",
            sink=PasteSink.AGY_GEMINI_KEY_FILE,
            signup_url="https://aistudio.google.com/apikey",
            key_hint="AIza... or AQ...",
        ),
    ),
)

# grok
# `grok login` prints a page to open and then asks its sign-in server whether the page was approved,
# so the page can be approved on any device and nothing comes back to the CLI. The binding pins
# grok's sign-in menu off (``GrokAccountBinding.cli_env``), so the page is always Cursor's.

_GROK_URL_CHARSET: Final = r"[A-Za-z0-9%&=?_.~/:+#-]"
_GROK_URL_SCRAPE = Scrape(
    trigger=r"https://cursor\.com/\S*",
    strict=rf"https://cursor\.com/{_GROK_URL_CHARSET}*",
    continuation=rf"^{_GROK_URL_CHARSET}+$",
)
_GROK_FAILURES: Final = ((r"Sign-in failed: ?([^\r\n]*)", "{1}"),)

LANE_GROK = _lane(
    "grok",
    subtitle="Signs in through Cursor. Free accounts have some limited usage.",
    methods=(
        PtyMethod(
            id="cursor",
            label="Continue with Cursor",
            description="Approve the sign-in on Cursor's page, from any device.",
            credential_kind=ProviderCredentialKind.SUBSCRIPTION,
            argv=("login",),
            scrape=_GROK_URL_SCRAPE,
            success=r"Signed in",
            failures=_GROK_FAILURES,
            # grok prints its page as plain lines, with no frames.
            frame_marker=None,
            is_code_pasted_back=False,
        ),
    ),
)

# pi
# Both pi lanes are plain file writes. pi's auth.json is a map keyed by provider id, so
# "one provider per account folder" is our rule, not pi's -- we simply never write two.

LANE_OPENCODE_GO = _lane(
    "opencode-go",
    subtitle="A subscription to a selection of open models.",
    methods=(
        PasteMethod(
            id="api_key",
            label="Paste your Opencode Go key",
            description="One key for every model on your Opencode Go subscription.",
            sink=PasteSink.PI_AUTH_JSON,
            signup_url="https://opencode.ai/go",
        ),
    ),
)

# Same shape as Opencode Go, because it is the same thing: a named provider that runs on pi
# and signs in by pasting a key. Its own row rather than an entry in the generic API-key list
# so it can carry a subtitle saying what the account gets you -- the generic row cannot, since
# it speaks for twenty-eight providers at once.
LANE_OPENROUTER = _lane(
    "openrouter",
    subtitle="Models from many providers on one key.",
    methods=(
        PasteMethod(
            id="api_key",
            label="Paste your OpenRouter key",
            description="",
            sink=PasteSink.PI_AUTH_JSON,
            signup_url="https://openrouter.ai/keys",
        ),
    ),
)

LANE_API_KEY = _lane(
    "api-key",
    subtitle="Paste any provider's key directly",
    methods=(
        PasteMethod(
            id="api_key",
            label="Paste an API key",
            description="Pick the provider, then paste its key.",
            sink=PasteSink.PI_AUTH_JSON,
        ),
    ),
)


_LANES_BY_ID: Final[dict[str, Lane]] = {
    lane.id: lane
    for lane in (
        LANE_ANTHROPIC,
        LANE_OPENAI,
        LANE_GOOGLE,
        LANE_GROK,
        LANE_OPENCODE_GO,
        LANE_OPENROUTER,
        LANE_API_KEY,
    )
}

# In the provider chooser's display order, which is the library's.
LANES: Final[tuple[Lane, ...]] = tuple(_LANES_BY_ID[account_type.id] for account_type in ACCOUNT_TYPES)


def get_lane(lane_id: str) -> Lane:
    lane = _LANES_BY_ID.get(lane_id)
    if lane is None:
        raise LaneNotFoundError(f"no such lane: {lane_id}")
    return lane


def get_method(lane_id: str, method_id: str) -> SignInMethod:
    lane = get_lane(lane_id)
    for method in lane.methods:
        if method.id == method_id:
            return method
    raise LaneNotFoundError(f"lane {lane_id} has no method {method_id}")
