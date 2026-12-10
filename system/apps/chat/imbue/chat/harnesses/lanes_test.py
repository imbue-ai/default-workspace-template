"""Tests for the lane table.

Most of these guard the table itself rather than logic: it is a hand-written pile of
regexes, argv and keystrokes, and a typo in any of them fails at sign-in time against a real
CLI -- the slowest possible place to find out.
"""

import re

import pytest

from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.lanes import AppServerMethod
from imbue.chat.harnesses.lanes import CodexLogin
from imbue.chat.harnesses.lanes import HARNESS_LABEL
from imbue.chat.harnesses.lanes import LANES
from imbue.chat.harnesses.lanes import LANE_ANTHROPIC
from imbue.chat.harnesses.lanes import LANE_API_KEY
from imbue.chat.harnesses.lanes import LANE_GOOGLE
from imbue.chat.harnesses.lanes import LANE_GROK
from imbue.chat.harnesses.lanes import LANE_OPENAI
from imbue.chat.harnesses.lanes import LaneNotFoundError
from imbue.chat.harnesses.lanes import PasteMethod
from imbue.chat.harnesses.lanes import PasteSink
from imbue.chat.harnesses.lanes import PtyMethod
from imbue.chat.harnesses.lanes import account_label
from imbue.chat.harnesses.lanes import get_lane
from imbue.chat.harnesses.lanes import get_method
from imbue.chat.harnesses.lanes import numbered_provider


def test_lane_ids_are_unique() -> None:
    ids = [lane.id for lane in LANES]
    assert len(ids) == len(set(ids))


def test_every_lane_has_a_primary_method_and_unique_method_ids() -> None:
    for lane in LANES:
        assert lane.methods, f"{lane.id} has no methods"
        method_ids = [m.id for m in lane.methods]
        assert len(method_ids) == len(set(method_ids)), f"{lane.id} repeats a method id"


def test_every_harness_a_lane_names_has_a_label() -> None:
    """The label is the "(Claude Code)" half of every account row; a missing one would
    render an account nobody can attribute."""
    for lane in LANES:
        assert lane.harness in HARNESS_LABEL


def test_every_pattern_in_the_table_compiles() -> None:
    for lane in LANES:
        for method in lane.methods:
            if not isinstance(method, PtyMethod):
                continue
            for pattern in (
                method.scrape.trigger,
                method.scrape.strict,
                method.scrape.continuation,
                method.expect_before_keys,
                method.success,
                *(p for p, _ in method.failures),
            ):
                if pattern is not None:
                    re.compile(pattern)


def test_a_scrape_trigger_matches_what_its_strict_pattern_matches() -> None:
    """The trigger only wakes `expect`; if it can fire on text the strict pattern would
    never claim, the flow wakes up and then finds nothing to extract."""
    samples = {
        "anthropic": "https://claude.ai/oauth/authorize?code=1",
        "google": "https://accounts.google.com/o/oauth2/auth?client_id=x",
        "grok": "https://cursor.com/loginDeepControl?challenge=x&uuid=y&mode=login",
    }
    for lane_id, sample in samples.items():
        method = get_lane(lane_id).methods[0]
        assert isinstance(method, PtyMethod)
        assert re.search(method.scrape.trigger, sample), lane_id
        assert re.search(method.scrape.strict, sample), lane_id


def test_chatgpt_signs_in_through_codexs_app_server_in_a_browser_first() -> None:
    """The browser login needs the desktop app's relay; the device login is the fallback without one."""
    browser, device, api_key = LANE_OPENAI.methods
    assert isinstance(browser, AppServerMethod)
    assert (browser.id, browser.login) == ("chatgpt", CodexLogin.BROWSER)
    assert browser.label == "Use your ChatGPT plan (runs on Codex)"
    assert isinstance(device, AppServerMethod)
    assert (device.id, device.login) == ("device", CodexLogin.DEVICE)
    assert isinstance(api_key, PasteMethod)
    assert api_key.sink is PasteSink.CODEX_AUTH_JSON


def test_the_google_lane_reads_as_gemini_but_signs_in_with_a_google_account() -> None:
    """The user picks the lane by its Gemini name, while stored accounts and the frontend's marks key on its id."""
    assert (LANE_GOOGLE.id, LANE_GOOGLE.provider_name) == ("google", "Gemini")
    assert [method.label for method in LANE_GOOGLE.methods] == ["Continue with Google", "Use a Google Cloud project"]


def test_agy_methods_assert_the_menu_before_typing() -> None:
    """agy's keystrokes are a blind script: without a screen assertion, a reordered menu
    silently selects a different login method and nothing fails."""
    for method in LANE_GOOGLE.methods:
        assert isinstance(method, PtyMethod)
        assert method.expect_before_keys, method.id
        assert method.keys


def test_agy_declares_no_frame_marker() -> None:
    """It renders without Ink's synchronized updates, so the replay sees only the final
    screen. Recorded here so a future frame-marker default cannot silently apply to it."""
    for method in LANE_GOOGLE.methods:
        assert isinstance(method, PtyMethod)
        assert method.frame_marker is None


def test_grok_signs_in_with_one_terminal_method_that_takes_nothing_back() -> None:
    """grok asks its sign-in server whether the page was approved; a pasted key does not sign it in."""
    (method,) = LANE_GROK.methods
    assert isinstance(method, PtyMethod)
    assert (LANE_GROK.harness, method.argv, method.keys) == (HarnessType.GROK, ("login",), ())
    assert not method.is_code_pasted_back
    assert method.frame_marker is None


def test_setup_token_is_the_one_method_whose_output_is_the_credential() -> None:
    method = get_method("anthropic", "setup_token")
    assert isinstance(method, PtyMethod)
    assert method.result_scrape is not None
    assert method.result_sink is not None


def test_both_pi_lanes_are_paste_only() -> None:
    """No terminal is involved on pi, which is why neither lane needs a promote probe."""
    for lane in (get_lane("opencode-go"), LANE_API_KEY):
        assert lane.harness is HarnessType.PI_CODING
        for method in lane.methods:
            assert isinstance(method, PasteMethod)


def test_only_the_key_lanes_offer_key_providers() -> None:
    assert LANE_API_KEY.key_providers
    assert get_lane("opencode-go").key_providers
    assert LANE_ANTHROPIC.key_providers == ()
    assert LANE_OPENAI.key_providers == ()


def test_key_provider_ids_are_unique_within_a_lane() -> None:
    for lane in LANES:
        ids = [k.provider_id for k in lane.key_providers]
        assert len(ids) == len(set(ids)), lane.id


def test_account_label_numbers_from_the_second() -> None:
    assert account_label("Anthropic", HarnessType.CLAUDE, 1) == "Anthropic (Claude Code)"
    assert account_label("Anthropic", HarnessType.CLAUDE, 2) == "Anthropic 2 (Claude Code)"
    # The key lane's display noun is the provider, not the words "API key".
    assert account_label("OpenRouter", HarnessType.PI_CODING, 1) == "OpenRouter (Pi)"


def test_the_number_sits_on_the_provider_noun() -> None:
    """It has to: the row draws the provider and the harness as two separate spans, so a
    number trailing the composed string has nowhere to be drawn."""
    assert numbered_provider("Anthropic", 1) == "Anthropic"
    assert numbered_provider("Anthropic", 2) == "Anthropic 2"


def test_lookups_raise_on_unknown_ids() -> None:
    with pytest.raises(LaneNotFoundError):
        get_lane("nope")
    with pytest.raises(LaneNotFoundError):
        get_method("anthropic", "nope")
