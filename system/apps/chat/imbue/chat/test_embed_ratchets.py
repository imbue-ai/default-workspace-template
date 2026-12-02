"""Project-specific ratchets confining the chat page's cross-frame messaging to the shared boundaries.

The dictation library the chat page compiles in (``system/libs/workspace_voice``) is held to its own allowlist
here too: it holds the page's side of the Imbue Studio chrome's speech service, which it reaches only through the
embed module's functions the chat page hands it.

The chat page is an app page: it reaches the shell only through the shared library's
``app_contract.ts`` and the Imbue Studio chrome only through its ``embed.ts`` (whose messages the
shell relays). Nothing in this frontend touches ``postMessage`` or registers a ``message``
listener itself, except the chat root's relay for the frame it nests; any NEW file that does
fails at once, so the whole message surface stays in the allowlisted files. Lives outside ``test_ratchets.py`` because that file must
define the same test set across every project (enforced by ``test_meta_ratchets.py``).
"""

from pathlib import Path

import pytest
from inline_snapshot import snapshot

from imbue.imbue_common.ratchet_testing.common_ratchets import RatchetRuleInfo
from imbue.imbue_common.ratchet_testing.core import FileExtension
from imbue.imbue_common.ratchet_testing.core import RegexPattern
from imbue.imbue_common.ratchet_testing.core import check_regex_ratchet

_FRONTEND_SRC = Path(__file__).parent.parent.parent / "frontend" / "src"
# The dictation library the chat frontend compiles in, which holds the page's side of the app's speech service.
_VOICE_LIBRARY_SRC = Path(__file__).parent.parent.parent.parent.parent / "libs" / "workspace_voice" / "src"

pytestmark = [pytest.mark.xdist_group(name="ratchets"), pytest.mark.frontend]

_RAW_POST_MESSAGE_RULE = RatchetRuleInfo(
    rule_name="raw postMessage / message-listener usages in the chat frontend",
    rule_description=(
        "Cross-frame messaging must flow through the shared library's boundary modules: the shell "
        "through app_contract.ts (connectToShell) and the Imbue Studio chrome through embed.ts "
        "(sendToEmbedder / setEmbedderMessageHandler), so the whole message surface stays in "
        "auditable, allowlisted files with each boundary's source checks and payload validation "
        "applied. Do not call postMessage or register 'message' listeners here -- extend a boundary "
        "module in system/libs/workspace_ui instead."
    ),
)

# The test suites stand in windows and listeners to exercise the page against the boundaries;
# ``root/relay.ts`` is the chat root's declared relay (desktop-interface contracts.md section
# 7): it forwards the inner chat page's ``minds:`` messages and its ``shell:focused`` and
# ``shell:open`` to the shell (a ``shell:open`` of the root's own path it answers itself, by
# selecting that chat), and nothing else touches the primitives.
_ALLOWED_FILES = ("*.test.ts", "root/relay.ts")

_RETIRED_ADDRESS_RULE = RatchetRuleInfo(
    rule_name="retired address spellings (app:, chat:, terminal:, service:, url:, subagent:) in the chat frontend",
    rule_description=(
        "There are no address strings: a window is an app name and a path under its origin "
        "(desktop-interface contracts.md section 1), and the tabbed shell's app:<name>?instance=<key> and "
        "the older per-kind refs are gone with it. Do not spell one here -- ask the shell for a window "
        "by app name and path through the app contract instead."
    ),
)

# A string literal that starts with a retired ref prefix. Anchored on the opening quote so
# ordinary keys such as ``url: string`` and prose in comments do not count.
_RETIRED_ADDRESS_PATTERN = RegexPattern(
    r"""["'`](?:app|chat|chat-terminal|terminal|service|url|subagent):""", multiline=False
)


def test_prevent_raw_post_message_outside_the_shared_boundaries() -> None:
    pattern = RegexPattern(r"""postMessage\(|addEventListener\(\s*["']message["']""", multiline=False)
    chunks = check_regex_ratchet(_FRONTEND_SRC, FileExtension(".ts"), pattern, _ALLOWED_FILES)
    assert len(chunks) <= snapshot(0), _RAW_POST_MESSAGE_RULE.format_failure(chunks)


_VOICE_LIBRARY_POST_MESSAGE_RULE = RatchetRuleInfo(
    rule_name="raw postMessage / message-listener usages in the dictation library",
    rule_description=(
        "The dictation library reaches the Imbue Studio chrome only through the embed module's send and "
        "handler functions the chat page hands it (studioVoice.ts), so its only messaging of its own is its "
        "engine worker's and the channel between a workspace's own pages, in the allowlisted modules. Do not "
        "call postMessage or register 'message' listeners anywhere else in it -- take the chrome's messages "
        "through the functions handed in, or extend one of the allowlisted modules."
    ),
)

_VOICE_LIBRARY_ALLOWED_FILES = (
    "*.test.ts",
    # The page's own engine worker: the host that answers its ports.
    "workerHost.ts",
    # The page's own engine worker: the client's port to it.
    "workerClient.ts",
    # The BroadcastChannel between a workspace's own pages, on which a dictation's start is said.
    "dictation.ts",
    # The BroadcastChannel between a workspace's own pages, on which a model being asked for is said.
    "speechModel.ts",
)


def test_prevent_raw_post_message_in_the_dictation_library() -> None:
    pattern = RegexPattern(r"""postMessage\(|addEventListener\(\s*["']message["']""", multiline=False)
    chunks = check_regex_ratchet(_VOICE_LIBRARY_SRC, FileExtension(".ts"), pattern, _VOICE_LIBRARY_ALLOWED_FILES)
    assert len(chunks) <= snapshot(0), _VOICE_LIBRARY_POST_MESSAGE_RULE.format_failure(chunks)


def test_prevent_retired_address_spellings() -> None:
    chunks = check_regex_ratchet(_FRONTEND_SRC, FileExtension(".ts"), _RETIRED_ADDRESS_PATTERN, _ALLOWED_FILES)
    assert len(chunks) <= snapshot(0), _RETIRED_ADDRESS_RULE.format_failure(chunks)
