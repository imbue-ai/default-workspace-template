"""The agy model list: how agy's own output becomes the picker's entries, and when it is fetched."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest

from imbue.chat.harnesses.antigravity.model import model_command
from imbue.chat.harnesses.antigravity.model_list import AgyModelList
from imbue.chat.harnesses.antigravity.model_list import AgyModelListError
from imbue.chat.harnesses.antigravity.model_list import AgyModelListSnapshot
from imbue.chat.harnesses.antigravity.model_list import agy_model_list_to_options
from imbue.chat.harnesses.antigravity.model_list import fetch_agy_model_list
from imbue.chat.harnesses.antigravity.model_list import parse_agy_models_output
from imbue.chat.harnesses.antigravity.testing import load_captured_model_list
from imbue.chat.harnesses.antigravity.testing import write_agy_model_list
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import validate_model_pick
from imbue.imbue_common.model_update import to_update

_FETCHED_AT = datetime(2026, 12, 8, tzinfo=timezone.utc)


def _effort_output(adjustable: bool, current: str | None, available: list[str]) -> str:
    data: dict[str, object] = {"adjustable": adjustable, "available": available}
    if current is not None:
        data["current"] = current
    return json.dumps({"status": "SUCCESS", "command": {"name": "effort", "data": data}})


# A plan that lists a model at three levels beside two models of fixed effort: the rows agy 1.5.8
# printed for these models on 2026-11-13, when they were still offered.
_MIXED_MODELS_OUTPUT = (
    "gemini-3.8-flash-high\tGemini 3.8 Flash (High)\n"
    "gemini-3.8-flash-medium\tGemini 3.8 Flash (Medium)\n"
    "gemini-3.8-flash-low\tGemini 3.8 Flash (Low)\n"
    "claude-sonnet-4-6\tClaude Sonnet 4.6 (Thinking)\n"
    "gpt-oss-120b-medium\tGPT-OSS 120B (Medium)\n"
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
    models_output = "".join(line + "\n" for line in _MIXED_MODELS_OUTPUT.splitlines()[:3])
    options = agy_model_list_to_options(_snapshot(models_output, effort_output_by_slug))
    assert [
        (option.id, tuple(effort.level for effort in option.efforts), option.default_effort) for option in options
    ] == expected


def _model_list_fetching(
    home_dir: Path, *snapshots: AgyModelListSnapshot | AgyModelListError
) -> tuple[AgyModelList, list[Path], threading.Event]:
    """A model list whose fetches answer ``snapshots`` in turn, each waiting for the returned event."""
    calls: list[Path] = []
    release = threading.Event()
    answers = list(snapshots)

    def fetch(home: Path) -> AgyModelListSnapshot:
        calls.append(home)
        assert release.wait(timeout=10)
        answer = answers.pop(0)
        if isinstance(answer, AgyModelListError):
            raise answer
        return answer

    return AgyModelList.build(home_dir, fetch), calls, release


def test_a_first_picker_open_waits_for_the_first_fetch(tmp_path: Path) -> None:
    captured = load_captured_model_list("starter_plan")
    model_list, calls, release = _model_list_fetching(tmp_path, captured)
    release.set()

    assert model_list.offer() == agy_model_list_to_options(captured)
    assert calls == [tmp_path]
    assert model_list.has_fetched()


def test_a_later_picker_open_shows_the_kept_list_at_once_and_refreshes_it_behind(tmp_path: Path) -> None:
    """The fetch takes seconds; the picker must not. It shows the kept list, and the next open sees the new one."""
    kept = _snapshot(_MIXED_MODELS_OUTPUT, {})
    fresh = load_captured_model_list("starter_plan")
    write_agy_model_list(tmp_path, kept)
    model_list, calls, release = _model_list_fetching(tmp_path, fresh)

    assert model_list.offer() == agy_model_list_to_options(kept)

    release.set()
    model_list.request_refresh().join(timeout=10)
    assert calls == [tmp_path]
    assert model_list.options() == agy_model_list_to_options(fresh)


def test_a_picker_reopened_within_a_minute_of_a_fetch_starts_no_other(tmp_path: Path) -> None:
    captured = load_captured_model_list("starter_plan")
    just_fetched = captured.model_copy_update(to_update(captured.field_ref().fetched_at, datetime.now(timezone.utc)))
    write_agy_model_list(tmp_path, just_fetched)
    model_list, calls, release = _model_list_fetching(tmp_path)
    release.set()

    assert model_list.offer() == agy_model_list_to_options(just_fetched)
    assert calls == []


def test_one_fetch_runs_at_a_time_for_a_home(tmp_path: Path) -> None:
    model_list, calls, release = _model_list_fetching(tmp_path, load_captured_model_list("starter_plan"))
    first = model_list.request_refresh()
    second = model_list.request_refresh()
    release.set()
    first.join(timeout=10)

    assert second is first
    assert calls == [tmp_path]


def test_a_failed_fetch_keeps_the_previous_list(tmp_path: Path) -> None:
    kept = load_captured_model_list("starter_plan")
    write_agy_model_list(tmp_path, kept)
    model_list, _, release = _model_list_fetching(tmp_path, AgyModelListError("agy models exited 1"))
    release.set()

    model_list.request_refresh().join(timeout=10)

    assert model_list.options() == agy_model_list_to_options(kept)


def _stub_agy_on_path(bin_dir: Path, log_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An ``agy`` at the front of PATH that logs each call and answers like agy 1.5.8 does."""
    flash_effort = _effort_output(True, "high", ["low", "medium", "high"])
    script = f"""#!/bin/sh
printf '%s|%s|%s\\n' "$HOME" "$PWD" "$*" >> '{log_path}'
case "$*" in
  *" models") printf 'Fetching available models...\\n' >&2; printf '%s' '{_MIXED_MODELS_OUTPUT}' ;;
  *"--model gemini-3.8-flash -p /effort"*) printf '%s\\n' '{flash_effort}' ;;
  *) echo 'error: invalid model selection' >&2; exit 1 ;;
esac
"""
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "agy"
    stub.write_text(script)
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def test_a_fetch_asks_the_agy_of_the_home_with_its_status_line_cleared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every agy run is the home's own -- HOME and working directory -- and clears ``statusLine``, which
    in an agent's home is mngr's ``statusline.sh`` and would record the probed model as the agent's.
    Each model listed at several levels has its base slug probed; the one probe agy rejects is dropped."""
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    log_path = tmp_path / "agy_calls.log"
    _stub_agy_on_path(tmp_path / "bin", log_path, monkeypatch)

    snapshot = fetch_agy_model_list(home_dir)

    calls = [line.split("|", 2) for line in log_path.read_text().splitlines()]
    assert {(home, Path(cwd).resolve()) for home, cwd, _ in calls} == {(str(home_dir), home_dir.resolve())}
    assert sorted(arguments for _, _, arguments in calls) == sorted(
        [
            '--settings {"statusLine": null} models',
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


def test_a_signed_out_agy_fails_the_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "agy"
    stub.write_text("#!/bin/sh\necho 'Please sign in to use Antigravity CLI.' >&2\nexit 1\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    with pytest.raises(AgyModelListError, match="Please sign in"):
        fetch_agy_model_list(tmp_path)
