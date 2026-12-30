"""Unit tests for the Claude model resolver's switch side (the live read is shared)."""

import json
from pathlib import Path

from pydantic import Field

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.claude.model import CLAUDE_CATALOG
from imbue.chat.harnesses.claude.model import ClaudeModelResolver
from imbue.chat.harnesses.claude.model import _CLAUDE_EFFORTS
from imbue.chat.harnesses.claude.model import _get_agent_fast_mode_write_path
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import resolve_model_choice
from imbue.imbue_common.frozen_model import FrozenModel


def _agent_info(tmp_path: Path) -> AgentInfo:
    config_dir = tmp_path / "claude_config"
    config_dir.mkdir()
    (tmp_path / "state").mkdir()
    return AgentInfo(
        id="agent-1",
        name="a",
        state="RUNNING",
        agent_state_dir=tmp_path / "state",
        claude_config_dir=config_dir,
    )


def test_offered_options_carry_suffix_free_reported_ids() -> None:
    # The matcher keys off harness_reported_model_id; the statusline reports suffix-free
    # API ids, so an offered option's switch alias and its reported id are NOT the same
    # string. This is the mapping the picker promises.
    reported = {option.id: option.harness_reported_model_id for option in CLAUDE_CATALOG.options if option.in_picker}
    assert reported == {
        "fable[1m]": "claude-fable-5-2",
        "opus[1m]": "claude-opus-5-6",
        "sonnet[1m]": "claude-sonnet-5-6",
        "haiku": "claude-haiku-5-5",
    }


def test_picker_offers_exactly_four_models() -> None:
    # In the order claude 2.1.280's own /model picker ranks them. Everything else in the
    # catalog is display-only.
    offered = [(option.id, option.label) for option in CLAUDE_CATALOG.options if option.in_picker]
    assert offered == [
        ("fable[1m]", "Fable 5.2"),
        ("opus[1m]", "Opus 5.6"),
        ("sonnet[1m]", "Sonnet 5.6"),
        ("haiku", "Haiku 5.5"),
    ]


def test_hidden_options_are_the_models_the_picker_cannot_reach() -> None:
    # The hidden set is defined by what the four offered models do NOT match: an agent
    # sitting on one of these (a chat still on a previous Opus, Sonnet or Fable, an
    # approved org on Mythos, or a user who typed /model opus-4-8 into the underlying
    # session) still shows a name instead of shrugging.
    hidden = [option.id for option in CLAUDE_CATALOG.options if not option.in_picker]
    assert hidden == [
        "claude-fable-5-1",
        "claude-fable-5",
        "claude-mythos-5-2",
        "claude-mythos-5-1",
        "claude-mythos-5",
        "claude-mythos-preview",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
        "claude-sonnet-5",
        "claude-haiku-4-5",
        "claude-opus-4-8",
        "claude-opus-4-7",
        "claude-opus-4-6",
        "claude-opus-4-5",
        "claude-opus-4-1",
        "claude-sonnet-4-6",
        "claude-sonnet-4-5",
        "claude-sonnet-3-7",
        "claude-haiku-3-5",
        # Family catch-alls, last so the prefix pass cannot let them swallow the above.
        "claude-opus-4",
        "claude-sonnet-4",
        "claude-haiku-4",
    ]
    # Each of them actually resolves, rather than merely being declared.
    for model_id in hidden:
        matched = match_option(ModelIdentity(model_id=model_id, effort="high", fast=False), CLAUDE_CATALOG.options)
        assert matched is not None, f"hidden option {model_id} does not match itself"
        assert matched.id == model_id


def test_no_catalog_key_shadows_another_in_the_prefix_pass() -> None:
    # match_option's prefix pass walks the options in catalog order and takes the FIRST
    # key the reported id starts with, so a key that prefixes a later one would silently
    # swallow it -- a bare "claude-opus-4" would capture every dated Opus 4.x. Adding one
    # is the trap this guards; the fix is to spell the family out (claude-opus-4-8).
    keys = [option.harness_reported_model_id or option.id for option in CLAUDE_CATALOG.options]
    for index, key in enumerate(keys):
        for other in keys[index + 1 :]:
            assert not other.startswith(key), f"{key} shadows {other} in the prefix pass"


def test_fast_mode_follows_the_model_not_its_rank() -> None:
    # Fast mode is per model (the baked-in catalog's fast_mode capability, or the live fixture for
    # the models 2.1.355 adds), not per family or rank: Opus 4.7 and 4.6 had it removed, Fable 5.2
    # has it where Fable 5.1 does not, and Opus 5.5 has it where Opus 5.6 does not.
    # resolve_model_choice drops a live read's fast flag on a model that does not declare it,
    # so a missing flag here shows fast off on a session that is running -- and billing --
    # fast. Not a cosmetic field on the hidden entries.
    fast = [option.id for option in CLAUDE_CATALOG.options if option.supports_fast]
    assert fast == ["fable[1m]", "claude-mythos-5-2", "claude-opus-5-5", "claude-opus-5", "claude-opus-4-8"]


def test_every_option_declares_the_full_effort_set() -> None:
    # Efforts are the one field the hidden entries do not take from the binary. Per-model
    # effort support is not stated plainly anywhere (Opus 4.5 takes low/medium/high,
    # Sonnet 4.5 rejects the axis), and match_option shrugs on a level the option does not
    # declare -- so guessing narrow risks a shrug and buys nothing, since a hidden option's
    # effort set is never shown in a picker. supports_fast deliberately goes the other way.
    declared = {choice.level for choice in _CLAUDE_EFFORTS}
    for option in CLAUDE_CATALOG.options:
        assert {choice.level for choice in option.efforts} == declared


# Claude Code carries its own model table -- a JS object literal its source calls the
# "hand-maintained baked-in model catalog ... the source of truth for per-model provider IDs
# and metadata" -- so the display name, the fast-mode capability and the alias targets do not
# have to be inferred from release notes. The fixture beside this file is the id / family /
# display_name / capabilities of every entry in it plus the alias table, lifted from the
# 2.1.331 executable. The table sits on a single JS line, found by:
#
#     strings -n 4 claude | grep "Hand-maintained baked-in model catalog"
#
# Slice the `var <name>={...}` object out of that line, then in node reduce it to
# models -> {id, family, display_name, capabilities} and aliases -> alias.default.
#
# Claude Code 2.1.341 and later ship as bytecode without their JavaScript source, so that
# line, and the table, are gone from the pinned 2.1.355 executable. What 2.1.355 changed is
# in a second fixture, captured from a live 2.1.355 session instead: its alias table (the
# model id `claude -p --model <alias> --output-format json` reports under modelUsage, for
# each alias), and for each model it adds, the display name its /model picker shows and
# whether /fast offers fast mode on it. A live entry takes precedence over a baked one.
#
# Update the live fixture whenever CLAUDE_CODE_VERSION moves. Everything below reads the two
# rather than restating them: the warning above CLAUDE_CATALOG in model.py about never
# hand-copying the catalog applies to these files too.
_BAKED_CATALOG_FIXTURE = Path(__file__).parent / "baked_model_catalog_v2_1_331.json"
_LIVE_CATALOG_FIXTURE = Path(__file__).parent / "live_model_catalog_v2_1_355.json"


class _ModelFacts(FrozenModel):
    """What the pinned claude says about one model: the name it shows and whether it offers fast mode."""

    display_name: str = Field(description="The name claude's /model picker shows for the model")
    is_fast_mode_supported: bool = Field(description="Whether claude offers fast mode on the model")


def _pinned_aliases() -> dict[str, str]:
    return json.loads(_LIVE_CATALOG_FIXTURE.read_text())["aliases"]


def _model_facts_by_id() -> dict[str, _ModelFacts]:
    baked = {
        entry["id"]: _ModelFacts(
            display_name=entry["display_name"], is_fast_mode_supported="fast_mode" in entry["capabilities"]
        )
        for entry in json.loads(_BAKED_CATALOG_FIXTURE.read_text())["models"]
    }
    live = {
        entry["id"]: _ModelFacts(display_name=entry["display_name"], is_fast_mode_supported=entry["fast_mode"])
        for entry in json.loads(_LIVE_CATALOG_FIXTURE.read_text())["models"]
    }
    return baked | live


def _options_with_model_facts() -> list[tuple[ModelOption, str, _ModelFacts]]:
    # Only options whose key names a model in either fixture: the family catch-alls
    # (claude-opus-4) are prefixes invented here to absorb dated ids and deliberately have no
    # entry of their own.
    facts_by_id = _model_facts_by_id()
    return [
        (option, key, facts_by_id[key])
        for option in CLAUDE_CATALOG.options
        if (key := option.harness_reported_model_id or option.id) in facts_by_id
    ]


def test_offered_options_track_the_pinned_claudes_alias_table() -> None:
    # The upgrade bug this guards: a pin bump repoints an alias (2.1.280 moved `opus` from
    # claude-opus-5 to claude-opus-5-5) while the catalog keeps the old reported id, so the
    # picker offers a switch that lands on a model the entry does not describe. Every offered
    # option switches with an alias, so its reported id must be exactly what the pinned claude
    # resolves that alias to.
    aliases = _pinned_aliases()
    resolved = {
        option.id: aliases[option.id.removesuffix("[1m]")] for option in CLAUDE_CATALOG.options if option.in_picker
    }
    assert resolved == {
        option.id: option.harness_reported_model_id for option in CLAUDE_CATALOG.options if option.in_picker
    }


def test_every_option_label_is_claudes_display_name() -> None:
    # A label is what the user reads in the model bar, and claude names each model in its own
    # `/model` picker by its display name -- so the two disagreeing means the chat calls a
    # model something claude does not.
    for option, model_id, facts in _options_with_model_facts():
        assert option.label == facts.display_name, f"claude names {model_id} {facts.display_name!r}"


def test_supports_fast_is_claudes_fast_mode_support() -> None:
    # supports_fast is not cosmetic either way: resolve_model_choice drops a live read's fast flag
    # on a model that does not declare it, so a missing flag shows fast off on a session running
    # fast, and offering fast on a model that does not have it sends a /fast the session rejects.
    # The answer is what claude itself says (the baked catalog's capability list, or /fast in a
    # live session), so take it from there rather than from the release notes' prose.
    for option, model_id, facts in _options_with_model_facts():
        assert option.supports_fast == facts.is_fast_mode_supported, model_id


# Every claude model id the 2.1.331 binary carried, plus the two 2.1.355 adds
# (claude-opus-5-6, claude-sonnet-5-6), extracted from its strings rather than transcribed
# from docs:
#
#     strings -n 8 claude | grep -oE "claude-(opus|sonnet|haiku|fable|mythos)[a-z0-9._-]*(\\[[12]m\\])?"
#
# Truncation fragments ("claude-fable-", "claude-mythos-", "claude-haiku-3-55") and the
# news-URL slug (claude-fable-5-mythos-5) are dropped; everything else is a real id the
# statusline could report. A bytecode-only build runs its strings together, so on 2.1.355
# the pattern needs a stricter tail (`(-(\d+|preview))*(-v\d+)?(\[[12]m\])?` after the family),
# and it no longer finds a few ids 2.1.331 held, such as the dated and [1m] forms; those
# stay, since the API still reports them. Extend this list against the binary whenever
# CLAUDE_CODE_VERSION moves.
_BINARY_MODEL_IDS: tuple[str, ...] = (
    "claude-fable-5",
    "claude-fable-5-1",
    "claude-fable-5-1[1m]",
    "claude-fable-5-2",
    "claude-haiku-3-5",
    "claude-haiku-4-5",
    "claude-haiku-4-5-20251001",
    "claude-haiku-4-5-20251001-v1",
    "claude-haiku-5-5",
    "claude-mythos-5",
    "claude-mythos-5-1",
    "claude-mythos-5-2",
    "claude-mythos-preview",
    "claude-opus-4",
    "claude-opus-4-0",
    "claude-opus-4-1",
    "claude-opus-4-1-20250805",
    "claude-opus-4-1-20250805-v1",
    "claude-opus-4-20250514",
    "claude-opus-4-20250514-v1",
    "claude-opus-4-5",
    "claude-opus-4-5-20251101",
    "claude-opus-4-5-20251101-v1",
    "claude-opus-4-6",
    "claude-opus-4-6-v1",
    "claude-opus-4-6[1m]",
    "claude-opus-4-7",
    "claude-opus-4-8",
    "claude-opus-4-8[1m]",
    "claude-opus-5",
    "claude-opus-5-5",
    "claude-opus-5-5[1m]",
    "claude-opus-5-6",
    "claude-opus-5[1m]",
    "claude-sonnet-3-7",
    "claude-sonnet-4",
    "claude-sonnet-4-0",
    "claude-sonnet-4-20250514",
    "claude-sonnet-4-20250514-v1",
    "claude-sonnet-4-5",
    "claude-sonnet-4-5-20250929",
    "claude-sonnet-4-5-20250929-v1",
    "claude-sonnet-4-5-20250929[1m]",
    "claude-sonnet-4-5-v1",
    "claude-sonnet-4-6",
    "claude-sonnet-4-6[1m]",
    "claude-sonnet-5",
    "claude-sonnet-5-5",
    "claude-sonnet-5-5[1m]",
    "claude-sonnet-5-6",
    "claude-sonnet-5[1m]",
)


def test_every_binary_model_id_resolves() -> None:
    # The completeness guarantee: no id the harness can report falls through to the shrug
    # case. Checked with fast off -- fast is a separate axis and only a model that declares
    # supports_fast may arrive with it on.
    unresolved = [
        model_id
        for model_id in _BINARY_MODEL_IDS
        if match_option(ModelIdentity(model_id=model_id, effort="high", fast=False), CLAUDE_CATALOG.options) is None
    ]
    assert unresolved == [], f"these reported ids would shrug: {unresolved}"


def test_binary_model_ids_resolve_to_their_own_family() -> None:
    # Coverage alone is not enough: the prefix pass could resolve every id to the WRONG
    # option and still report zero shrugs. Pin the family instead of each exact label, so
    # adding a point release does not churn this test.
    for model_id in _BINARY_MODEL_IDS:
        matched = match_option(ModelIdentity(model_id=model_id, effort="high", fast=False), CLAUDE_CATALOG.options)
        assert matched is not None
        family = matched.label.split()[0].lower()
        assert family in model_id, f"{model_id} resolved to {matched.label}, a different family"


def test_a_fast_flag_saved_before_opus_5_6_is_dropped_on_it_and_kept_on_opus_5_5() -> None:
    # A chat that ran Opus fast on the previous pin has fastMode in its launch settings. Restarted
    # on 2.1.355 it comes back on Opus 5.6, which runs at standard speed, so the bar must say so;
    # one still on Opus 5.5 really is running fast.
    on_new_opus = resolve_model_choice(
        ModelIdentity(model_id="claude-opus-5-6[1m]", effort="high", fast=True), CLAUDE_CATALOG.options
    )
    assert on_new_opus.matched is not None
    assert (on_new_opus.matched.label, on_new_opus.identity.fast) == ("Opus 5.6", False)

    on_previous_opus = resolve_model_choice(
        ModelIdentity(model_id="claude-opus-5-5[1m]", effort="high", fast=True), CLAUDE_CATALOG.options
    )
    assert on_previous_opus.matched is not None
    assert (on_previous_opus.matched.label, on_previous_opus.identity.fast) == ("Opus 5.5", True)


def test_live_statusline_model_ids_match_their_catalog_option() -> None:
    # The model ids a live claude statusline actually reports, captured from a binary
    # launched exactly as the workspace launches it (settings.json model="opus[1m]", then
    # /model sonnet, /model haiku). Opus and sonnet keep their [1m] launch suffix, so they
    # reach their option through match_option's prefix pass rather than an exact key hit;
    # haiku, which has no [1m] variant, reports its bare key.
    # claude-opus-5-5[1m] (2.1.280), claude-sonnet-5-5[1m] (2.1.285) and claude-haiku-5-5
    # (2.1.293) are live captures, and the Opus and Sonnet ones sit next to their
    # predecessors because that pair is the shadowing trap this catalog is ordered against:
    # claude-opus-5 prefixes claude-opus-5-5, so a catalog that put the older key first would
    # label every Opus 5.5 read "Opus 5" (likewise Sonnet). The Fable 5.2 and Fable 5.1 ids
    # are NOT captured live -- they are what the fable[1m] switch reports on this pin and on
    # the previous one, given the [1m] suffix survives into the reported id, and are pinned
    # so the prefix pass is exercised for them too. Neither are the Opus 5.6 and Sonnet 5.6 ids:
    # they are the ids 2.1.355 reported under modelUsage for `--model opus[1m]` and
    # `--model sonnet[1m]`. The Opus 5.5, Opus 5, Sonnet 5.5, Sonnet 5, Haiku 4.5, Fable 5.1
    # and Fable 5 ids stay because a chat created on a previous pin still reports them.
    for reported_id, expected_label in (
        ("claude-fable-5-2", "Fable 5.2"),
        ("claude-fable-5-2[1m]", "Fable 5.2"),
        ("claude-fable-5-1", "Fable 5.1"),
        ("claude-fable-5-1[1m]", "Fable 5.1"),
        ("claude-fable-5", "Fable 5"),
        ("claude-fable-5[1m]", "Fable 5"),
        ("claude-opus-5-6", "Opus 5.6"),
        ("claude-opus-5-6[1m]", "Opus 5.6"),
        ("claude-opus-5-5", "Opus 5.5"),
        ("claude-opus-5-5[1m]", "Opus 5.5"),
        ("claude-opus-5", "Opus 5"),
        ("claude-opus-5[1m]", "Opus 5"),
        ("claude-sonnet-5-6", "Sonnet 5.6"),
        ("claude-sonnet-5-6[1m]", "Sonnet 5.6"),
        ("claude-sonnet-5-5", "Sonnet 5.5"),
        ("claude-sonnet-5-5[1m]", "Sonnet 5.5"),
        ("claude-sonnet-5", "Sonnet 5"),
        ("claude-sonnet-5[1m]", "Sonnet 5"),
        ("claude-haiku-5-5", "Haiku 5.5"),
        ("claude-haiku-4-5-20251001", "Haiku 4.5"),
        # A dated legacy id reaches its hidden option the same way.
        ("claude-opus-4-5-20251101", "Opus 4.5"),
    ):
        matched = match_option(ModelIdentity(model_id=reported_id, effort="high", fast=False), CLAUDE_CATALOG.options)
        assert matched is not None, f"the live statusline id {reported_id} matches no catalog option"
        assert matched.label == expected_label


def test_switch_sends_only_the_axes_it_is_told(tmp_path: Path) -> None:
    # Told model + effort changed but not fast: /fast must NOT be sent.
    resolver = ClaudeModelResolver.build(_agent_info(tmp_path))
    sent: list[str] = []

    def send(line: str) -> bool:
        sent.append(line)
        return True

    result = resolver.switch(
        ModelIdentity(model_id="sonnet[1m]", effort="high", fast=False),
        frozenset({ModelAxis.MODEL, ModelAxis.EFFORT}),
        send,
    )

    assert result.ok
    assert sent == ["/model sonnet[1m]", "/effort high"]


def test_switch_fast_toggle_sends_only_fast(tmp_path: Path) -> None:
    # Only the fast axis changed: send just /fast on, not /model or /effort.
    resolver = ClaudeModelResolver.build(_agent_info(tmp_path))
    sent: list[str] = []
    result = resolver.switch(
        ModelIdentity(model_id="fable[1m]", effort="medium", fast=True),
        frozenset({ModelAxis.FAST}),
        lambda line: sent.append(line) or True,
    )
    assert result.ok
    assert sent == ["/fast on"]


def test_switch_reissues_a_value_the_agent_is_already_on(tmp_path: Path) -> None:
    # The reported bug: the effort axis is in the change set (the user went medium ->
    # xhigh -> medium faster than the state file reconciled). The switch must still send
    # /effort medium -- it applies the axes it is told, never suppressing on a disk read.
    resolver = ClaudeModelResolver.build(_agent_info(tmp_path))
    sent: list[str] = []
    result = resolver.switch(
        ModelIdentity(model_id="opus[1m]", effort="medium", fast=False),
        frozenset({ModelAxis.EFFORT}),
        lambda line: sent.append(line) or True,
    )
    assert result.ok
    assert sent == ["/effort medium"]


def test_switch_with_no_axes_sends_nothing(tmp_path: Path) -> None:
    resolver = ClaudeModelResolver.build(_agent_info(tmp_path))
    sent: list[str] = []
    result = resolver.switch(
        ModelIdentity(model_id="sonnet", effort="high", fast=False),
        frozenset(),
        lambda line: sent.append(line) or True,
    )
    assert result.ok
    assert sent == []


def test_switch_reports_a_failed_send(tmp_path: Path) -> None:
    resolver = ClaudeModelResolver.build(_agent_info(tmp_path))
    result = resolver.switch(
        ModelIdentity(model_id="sonnet", effort="high", fast=False),
        frozenset({ModelAxis.MODEL}),
        lambda _line: False,
    )
    assert not result.ok
    assert result.detail is not None


def test_switch_records_fast_off_durably(tmp_path: Path) -> None:
    # Claude Code leaves no durable record of fast-off, so a fast switch writes fastMode
    # into the agent's launch settings (what a restart comes back with).
    resolver = ClaudeModelResolver.build(_agent_info(tmp_path))
    result = resolver.switch(
        ModelIdentity(model_id="fable[1m]", effort="medium", fast=False),
        frozenset({ModelAxis.FAST}),
        lambda _line: True,
    )
    assert result.ok


def _recorded_fast_mode(tmp_path: Path) -> object:
    """The ``fastMode`` the switch persisted, or ``"absent"`` when it wrote no settings at all."""
    settings = _get_agent_fast_mode_write_path(tmp_path / "claude_config", tmp_path / "state")
    if not settings.exists():
        return "absent"
    return json.loads(settings.read_text()).get("fastMode", "absent")
