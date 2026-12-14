"""The agy model list: how agy's own output becomes the picker's entries, and when it is fetched."""

from __future__ import annotations

import json
import os
from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest
from ai_integration.testing import write_agy_sign_in

from imbue.chat.harnesses.antigravity.account_binding import write_gemini_api_key
from imbue.chat.harnesses.antigravity.model import model_command
from imbue.chat.harnesses.antigravity.model_list import AgyModelList
from imbue.chat.harnesses.antigravity.model_list import AgyModelListError
from imbue.chat.harnesses.antigravity.model_list import AgyModelListSnapshot
from imbue.chat.harnesses.antigravity.model_list import agy_model_list_to_options
from imbue.chat.harnesses.antigravity.model_list import fetch_agy_model_list
from imbue.chat.harnesses.antigravity.model_list import parse_agy_models_output
from imbue.chat.harnesses.antigravity.testing import ScriptedAgyFetch
from imbue.chat.harnesses.antigravity.testing import agy_models_output
from imbue.chat.harnesses.antigravity.testing import load_captured_model_list
from imbue.chat.harnesses.antigravity.testing import load_just_fetched_model_list
from imbue.chat.harnesses.antigravity.testing import write_agy_model_list
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import validate_model_pick

_FETCHED_AT = datetime(2026, 12, 8, tzinfo=timezone.utc)


def _effort_output(adjustable: bool, current: str | None, available: list[str]) -> str:
    data: dict[str, object] = {"adjustable": adjustable, "available": available}
    if current is not None:
        data["current"] = current
    return json.dumps({"status": "SUCCESS", "command": {"name": "effort", "data": data}})


# A plan that lists a model at three levels beside two models of fixed effort: the rows agy 1.5.8
# printed for these models on 2026-11-13, when they were still offered.
_FLASH_ROWS = (
    ("gemini-3.8-flash-high", "Gemini 3.8 Flash (High)"),
    ("gemini-3.8-flash-medium", "Gemini 3.8 Flash (Medium)"),
    ("gemini-3.8-flash-low", "Gemini 3.8 Flash (Low)"),
)
_MIXED_MODELS_OUTPUT = agy_models_output(
    (
        *_FLASH_ROWS,
        ("claude-sonnet-4-6", "Claude Sonnet 4.6 (Thinking)"),
        ("gpt-oss-120b-medium", "GPT-OSS 120B (Medium)"),
    )
)


def _snapshot(models_output: str, effort_output_by_slug: dict[str, str]) -> AgyModelListSnapshot:
    return AgyModelListSnapshot(
        models_output=models_output, effort_output_by_slug=effort_output_by_slug, fetched_at=_FETCHED_AT
    )


def test_the_captured_list_becomes_one_model_that_the_status_line_and_slash_command_agree_on() -> None:
    """agy prints a model once per effort level, in no particular order. The picker shows it once,
    with agy's levels low to high and its starting level, and every pick it can make both matches
    what the status line records for that pick and names a slug agy listed."""
    snapshot = load_captured_model_list("starter_plan")
    listed_slugs = {row.slug for row in parse_agy_models_output(snapshot.models_output)}

    options = agy_model_list_to_options(snapshot)

    assert [(option.id, option.label) for option in options] == [("gemini-4-hydrogen", "Gemini 4 Hydrogen")]
    (option,) = options
    assert [effort.level for effort in option.efforts] == ["low", "medium", "high", "xhigh"]
    assert option.default_effort == "high"
    for effort in option.efforts:
        recorded = ModelIdentity(model_id="Gemini 4 Hydrogen", effort=effort.level, fast=False)
        assert match_option(recorded, options) == option
        validate_model_pick(options, option.id, effort.level, fast=False)
        picked = ModelIdentity(model_id=option.id, effort=effort.level, fast=False)
        assert model_command(picked).removeprefix("/model ") in listed_slugs


def test_a_paid_plan_groups_each_model_by_effort_and_keeps_the_orchestrators_apart() -> None:
    """On a paid plan agy lists Gemini 4 and Claude 5.5 models at several levels each, and three
    Orchestrators whose names end in a model, not a level. Each model is one entry starting where agy
    starts it; "Orchestrator (Neon)" is not Orchestrator at a "neon" effort."""
    options = agy_model_list_to_options(load_captured_model_list("paid_plan"))

    assert [
        (option.id, option.label, tuple(effort.level for effort in option.efforts), option.default_effort)
        for option in options
    ] == [
        ("gemini-4-neon", "Gemini 4 Neon", ("low", "medium", "high", "xhigh"), "high"),
        ("gemini-4-carbon", "Gemini 4 Carbon", ("low", "medium", "high"), "medium"),
        ("gemini-4-hydrogen", "Gemini 4 Hydrogen", ("low", "medium", "high", "xhigh"), "medium"),
        ("gemini-pro-orchestrator-neon", "Orchestrator (Neon)", (), None),
        ("gemini-pro-orchestrator", "Orchestrator (Carbon)", (), None),
        ("gemini-pro-orchestrator-argon", "Orchestrator (Argon)", (), None),
        ("claude-opus-5-5", "Claude Opus 5.5", ("low", "medium", "high"), "medium"),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5", ("low", "medium", "high"), "medium"),
    ]


def test_models_of_fixed_effort_keep_their_whole_name() -> None:
    """A model whose effort agy will not change is one entry under its full name -- the status line
    records it with no effort -- even when that name ends in a level, as GPT-OSS's does."""
    snapshot = _snapshot(
        _MIXED_MODELS_OUTPUT,
        # The probe of GPT-OSS's base slug fails (agy does not know "gpt-oss-120b"), so it has no report.
        {"gemini-3.8-flash": _effort_output(True, "high", ["low", "medium", "high"])},
    )

    options = agy_model_list_to_options(snapshot)

    assert [(option.id, option.label, [effort.level for effort in option.efforts]) for option in options] == [
        ("gemini-3.8-flash", "Gemini 3.8 Flash", ["low", "medium", "high"]),
        ("claude-sonnet-4-6", "Claude Sonnet 4.6 (Thinking)", []),
        ("gpt-oss-120b-medium", "GPT-OSS 120B (Medium)", []),
    ]
    for recorded_name, expected_command in (
        ("Claude Sonnet 4.6 (Thinking)", "/model claude-sonnet-4-6"),
        ("GPT-OSS 120B (Medium)", "/model gpt-oss-120b-medium"),
    ):
        matched = match_option(ModelIdentity(model_id=recorded_name, effort=None, fast=False), options)
        assert matched is not None
        assert model_command(ModelIdentity(model_id=matched.id, effort=None, fast=False)) == expected_command


@pytest.mark.parametrize(
    ("effort_output_by_slug", "expected"),
    [
        # No report: listed at several levels is still one model, in agy's listing order, with no known start.
        ({}, [("gemini-3.8-flash", ("high", "medium", "low"), None)]),
        # agy says the effort is fixed: each row is a model of its own.
        (
            {"gemini-3.8-flash": _effort_output(False, None, [])},
            [
                ("gemini-3.8-flash-high", (), None),
                ("gemini-3.8-flash-medium", (), None),
                ("gemini-3.8-flash-low", (), None),
            ],
        ),
        # A level /effort offers but agy lists no slug for cannot be switched to, so it is left out.
        (
            {"gemini-3.8-flash": _effort_output(True, "medium", ["low", "medium", "high", "xhigh"])},
            [("gemini-3.8-flash", ("low", "medium", "high"), "medium")],
        ),
    ],
)
def test_the_effort_report_decides_whether_levels_are_one_model(
    effort_output_by_slug: dict[str, str], expected: list[tuple[str, tuple[str, ...], str | None]]
) -> None:
    options = agy_model_list_to_options(_snapshot(agy_models_output(_FLASH_ROWS), effort_output_by_slug))
    assert [
        (option.id, tuple(effort.level for effort in option.efforts), option.default_effort) for option in options
    ] == expected


def test_a_first_picker_open_waits_for_the_first_fetch(tmp_path: Path) -> None:
    captured = load_captured_model_list("starter_plan")
    fetch = ScriptedAgyFetch(captured)
    model_list = AgyModelList.build(tmp_path, fetch)

    assert model_list.offer() == agy_model_list_to_options(captured)
    assert fetch.homes == [tmp_path]
    assert model_list.has_fetched()


def test_a_later_picker_open_shows_the_kept_list_at_once_and_refreshes_it_behind(tmp_path: Path) -> None:
    """The fetch takes seconds; the picker must not. It shows the kept list, and the next open sees the new one."""
    kept = _snapshot(_MIXED_MODELS_OUTPUT, {})
    fresh = load_captured_model_list("starter_plan")
    write_agy_model_list(tmp_path, kept)
    fetch = ScriptedAgyFetch(fresh, is_held=True)
    model_list = AgyModelList.build(tmp_path, fetch)

    assert model_list.offer() == agy_model_list_to_options(kept)

    fetch.release.set()
    model_list.request_refresh().join(timeout=10)
    assert fetch.homes == [tmp_path]
    assert model_list.options() == agy_model_list_to_options(fresh)


def test_a_picker_reopened_within_a_minute_of_a_fetch_starts_no_other(tmp_path: Path) -> None:
    just_fetched = load_just_fetched_model_list("starter_plan")
    write_agy_model_list(tmp_path, just_fetched)
    fetch = ScriptedAgyFetch()
    model_list = AgyModelList.build(tmp_path, fetch)

    assert model_list.offer() == agy_model_list_to_options(just_fetched)
    assert fetch.homes == []


def test_one_fetch_runs_at_a_time_for_a_home(tmp_path: Path) -> None:
    fetch = ScriptedAgyFetch(load_captured_model_list("starter_plan"), is_held=True)
    model_list = AgyModelList.build(tmp_path, fetch)
    first = model_list.request_refresh()
    second = model_list.request_refresh()
    fetch.release.set()
    first.join(timeout=10)

    assert second is first
    assert fetch.homes == [tmp_path]


def test_a_failed_fetch_keeps_the_previous_list(tmp_path: Path) -> None:
    kept = load_captured_model_list("starter_plan")
    write_agy_model_list(tmp_path, kept)
    model_list = AgyModelList.build(tmp_path, ScriptedAgyFetch(AgyModelListError("agy models exited 1")))

    model_list.request_refresh().join(timeout=10)

    assert model_list.options() == agy_model_list_to_options(kept)


def _put_agy_on_path(bin_dir: Path, script: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Install ``script`` as the ``agy`` at the front of PATH."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "agy"
    stub.write_text(script)
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def _logging_agy_script(log_path: Path) -> str:
    """An ``agy`` that logs each call's home, directory, Gemini API key and arguments to ``log_path``, and answers
    like agy 1.5.8 does."""
    flash_effort = _effort_output(True, "high", ["low", "medium", "high"])
    return f"""#!/bin/sh
printf '%s|%s|%s|%s\\n' "$HOME" "$PWD" "${{GEMINI_API_KEY-unset}}" "$*" >> '{log_path}'
case "$*" in
  *" models") printf 'Fetching available models...\\n' >&2; printf '%s' '{_MIXED_MODELS_OUTPUT}' ;;
  *"--model gemini-3.8-flash -p /effort"*) printf '%s\\n' '{flash_effort}' ;;
  *) echo 'error: invalid model selection' >&2; exit 1 ;;
esac
"""


def _logged_agy_calls(log_path: Path) -> list[tuple[str, Path, str, str]]:
    """The home, directory, Gemini API key and arguments of each call ``_logging_agy_script`` logged."""
    calls = []
    for line in log_path.read_text().splitlines():
        home, cwd, gemini_api_key, arguments = line.split("|", 3)
        calls.append((home, Path(cwd).resolve(), gemini_api_key, arguments))
    return calls


def test_a_fetch_asks_the_agy_of_the_home_with_its_status_line_cleared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every agy run is the home's own -- HOME and working directory -- and clears ``statusLine`` for
    itself alone. Each model listed at several levels has its base slug probed; the one probe agy
    rejects is dropped."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    log_path = tmp_path / "agy_calls.log"
    _put_agy_on_path(tmp_path / "bin", _logging_agy_script(log_path), monkeypatch)

    snapshot = fetch_agy_model_list(home_dir)

    calls = _logged_agy_calls(log_path)
    assert {(home, cwd, gemini_api_key) for home, cwd, gemini_api_key, _ in calls} == {
        (str(home_dir), home_dir.resolve(), "unset")
    }
    assert sorted(arguments for _, _, _, arguments in calls) == sorted(
        [
            '--settings {"statusLine": null} --output-format json models',
            '--settings {"statusLine": null} --model gemini-3.8-flash -p /effort --output-format json',
            '--settings {"statusLine": null} --model gpt-oss-120b -p /effort --output-format json',
        ]
    )
    assert list(snapshot.effort_output_by_slug) == ["gemini-3.8-flash"]
    assert [option.id for option in agy_model_list_to_options(snapshot)] == [
        "gemini-3.8-flash",
        "claude-sonnet-4-6",
        "gpt-oss-120b-medium",
    ]


_GEMINI_KEY = "AIzaSyD-test-key-61ac0d"
_KEY_SESSION_SETTINGS = '{"statusLine": null, "modelProvider": "gemini"}'


def test_a_fetch_for_an_account_on_a_gemini_key_runs_agy_on_that_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """agy runs on a key only when it is exported and the session's ``modelProvider`` is ``gemini``."""
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    write_gemini_api_key(home_dir, _GEMINI_KEY, None)
    log_path = tmp_path / "agy_calls.log"
    _put_agy_on_path(tmp_path / "bin", _logging_agy_script(log_path), monkeypatch)

    fetch_agy_model_list(home_dir)

    calls = _logged_agy_calls(log_path)
    assert {gemini_api_key for _, _, gemini_api_key, _ in calls} == {_GEMINI_KEY}
    assert sorted(arguments for _, _, _, arguments in calls) == sorted(
        [
            f"--settings {_KEY_SESSION_SETTINGS} --output-format json models",
            f"--settings {_KEY_SESSION_SETTINGS} --model gemini-3.8-flash -p /effort --output-format json",
            f"--settings {_KEY_SESSION_SETTINGS} --model gpt-oss-120b -p /effort --output-format json",
        ]
    )


def _environment_logging_agy_script(log_path: Path, names: tuple[str, ...]) -> str:
    """An ``agy`` that logs each of ``names`` it runs with (``unset`` when absent) to ``log_path`` and lists models."""
    fields = " ".join(f"{name}=${{{name}-unset}}" for name in names)
    return f"""#!/bin/sh
printf '%s\\n' "{fields}" >> '{log_path}'
case "$*" in
  *" models") printf '%s' '{_MIXED_MODELS_OUTPUT}' ;;
  *) exit 1 ;;
esac
"""


_OTHER_GOOGLE_CREDENTIALS = {
    "GOOGLE_API_KEY": "ambient-google-key",
    "GOOGLE_CLOUD_PROJECT": "ambient-project",
    "GOOGLE_CLOUD_LOCATION": "us-central1",
    "AGY_LLM_GATEWAY_URL": "https://gateway",
}


@pytest.mark.parametrize("is_on_gemini_key", [True, False], ids=["gemini-key", "google-sign-in"])
def test_a_fetch_drops_other_google_credentials_only_for_an_account_on_a_gemini_key(
    is_on_gemini_key: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a key, a Cloud project and location or another credential from the environment would outrank the key."""
    for name, value in _OTHER_GOOGLE_CREDENTIALS.items():
        monkeypatch.setenv(name, value)
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    if is_on_gemini_key:
        write_gemini_api_key(home_dir, _GEMINI_KEY, None)
    else:
        write_agy_sign_in(home_dir)
    log_path = tmp_path / "agy_env.log"
    _put_agy_on_path(
        tmp_path / "bin", _environment_logging_agy_script(log_path, tuple(_OTHER_GOOGLE_CREDENTIALS)), monkeypatch
    )

    fetch_agy_model_list(home_dir)

    expected = " ".join(
        f"{name}={'unset' if is_on_gemini_key else value}" for name, value in _OTHER_GOOGLE_CREDENTIALS.items()
    )
    assert set(log_path.read_text().splitlines()) == {expected}


def test_a_fetch_for_an_account_signed_in_with_google_ignores_a_key_beside_the_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    write_gemini_api_key(home_dir, _GEMINI_KEY, None)
    write_agy_sign_in(home_dir)
    log_path = tmp_path / "agy_calls.log"
    _put_agy_on_path(tmp_path / "bin", _logging_agy_script(log_path), monkeypatch)

    fetch_agy_model_list(home_dir)

    calls = _logged_agy_calls(log_path)
    assert calls
    for _, _, gemini_api_key, arguments in calls:
        assert gemini_api_key == "unset"
        assert arguments.startswith('--settings {"statusLine": null} ')


def test_a_signed_out_agy_fails_the_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _put_agy_on_path(
        tmp_path / "bin", "#!/bin/sh\necho 'Please sign in to use Antigravity CLI.' >&2\nexit 1\n", monkeypatch
    )

    with pytest.raises(AgyModelListError, match="Please sign in"):
        fetch_agy_model_list(tmp_path)
