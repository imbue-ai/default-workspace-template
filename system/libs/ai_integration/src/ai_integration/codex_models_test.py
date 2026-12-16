import json
import time
from pathlib import Path

import pytest

from ai_integration.codex_models import (
    CodexAccountModel,
    CodexModelProbeError,
    choose_small_codex_model,
    codex_model_effort_levels,
    codex_model_options_path,
    newest_codex_model_in,
    parse_codex_account_models,
    probe_codex_model_entries,
    read_codex_account_models,
    read_codex_model_entries,
    write_codex_model_entries,
)
from ai_integration.data_types import AIEffort
from ai_integration.testing import (
    STUB_CODEX_APP_SERVER,
    codex_model_entry,
    write_stub_executable,
)

_HANGING_STUB = """
import sys
for line in sys.stdin:
    pass
"""


def _models(*entries: dict[str, object]) -> tuple[CodexAccountModel, ...]:
    return parse_codex_account_models(entries)


def _serve_models(
    monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path, *entries: dict[str, object]
) -> None:
    write_stub_executable(stub_bin_dir, "codex", STUB_CODEX_APP_SERVER)
    monkeypatch.setenv("STUB_CODEX_MODELS", json.dumps(list(entries)))


def test_the_probe_answers_the_entries_the_accounts_codex_lists_as_they_are(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    luna = {**codex_model_entry("gpt-5.6-luna"), "serviceTiers": [{"id": "priority"}]}
    _serve_models(monkeypatch, stub_bin_dir, luna, codex_model_entry("gpt-6-sol"))

    entries = probe_codex_model_entries(tmp_path, timeout_seconds=8.0)

    assert entries == (luna, codex_model_entry("gpt-6-sol"))


def test_the_probe_runs_codex_bound_to_the_account_with_no_ambient_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    _serve_models(monkeypatch, stub_bin_dir)
    record = tmp_path / "record.jsonl"
    monkeypatch.setenv("STUB_CODEX_RECORD", str(record))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-ambient-key-for-another-account")
    account_dir = tmp_path / "account"
    account_dir.mkdir()

    probe_codex_model_entries(account_dir, timeout_seconds=8.0)

    observed = json.loads(record.read_text())
    assert observed["codex_home"] == str(account_dir)
    assert observed["has_openai_api_key"] is False


def test_a_codex_that_exits_without_answering_is_reported_at_once_in_its_own_words(
    tmp_path: Path, stub_bin_dir: Path
) -> None:
    write_stub_executable(
        stub_bin_dir,
        "codex",
        "import sys\nsys.stderr.write(\"not signed in; run 'codex login'\\n\")\nsys.exit(1)\n",
    )
    started = time.monotonic()

    with pytest.raises(CodexModelProbeError, match="not signed in"):
        probe_codex_model_entries(tmp_path, timeout_seconds=20.0)

    assert time.monotonic() - started < 5.0


def test_a_codex_that_never_answers_is_given_up_on_at_the_timeout(
    tmp_path: Path, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _HANGING_STUB)
    started = time.monotonic()

    with pytest.raises(CodexModelProbeError, match="did not answer in time"):
        probe_codex_model_entries(tmp_path, timeout_seconds=1.0)

    assert time.monotonic() - started < 5.0


def test_a_codex_answering_an_error_raises_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    _serve_models(monkeypatch, stub_bin_dir)
    monkeypatch.setenv("STUB_CODEX_MODEL_LIST_ERROR", "requires a sign-in")

    with pytest.raises(CodexModelProbeError, match="requires a sign-in"):
        probe_codex_model_entries(tmp_path, timeout_seconds=8.0)


def test_a_codex_that_cannot_be_run_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    (stub_bin_dir / "codex").write_text("not a program")
    monkeypatch.setenv("PATH", str(stub_bin_dir))

    with pytest.raises(CodexModelProbeError, match="could not start codex"):
        probe_codex_model_entries(tmp_path, timeout_seconds=8.0)


def test_kept_entries_read_back_whole(tmp_path: Path) -> None:
    entries = (
        {**codex_model_entry("gpt-5.6-luna"), "displayName": "GPT-5.6 Luna"},
        codex_model_entry("gpt-6-sol", is_default=True),
    )
    path = codex_model_options_path(tmp_path)

    write_codex_model_entries(path, entries)

    assert read_codex_model_entries(path) == entries


def test_entries_are_kept_in_a_folder_made_for_them(tmp_path: Path) -> None:
    path = codex_model_options_path(tmp_path / "plugin" / "codex" / "home")

    write_codex_model_entries(path, (codex_model_entry("gpt-6-sol"),))

    assert read_codex_model_entries(path) == (codex_model_entry("gpt-6-sol"),)
    assert [entry.name for entry in path.parent.iterdir()] == [path.name]


@pytest.mark.parametrize(
    "text", ["", "{not json", "[]", '{"models": {}}', '{"other": []}']
)
def test_a_kept_list_that_cannot_be_read_reads_as_none(
    tmp_path: Path, text: str
) -> None:
    path = codex_model_options_path(tmp_path)
    path.write_text(text)

    assert read_codex_model_entries(path) == ()


def test_the_accounts_models_come_from_the_kept_list_without_asking_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    _serve_models(monkeypatch, stub_bin_dir, codex_model_entry("gpt-6-sol"))
    record = tmp_path / "record.jsonl"
    monkeypatch.setenv("STUB_CODEX_RECORD", str(record))
    write_codex_model_entries(
        codex_model_options_path(tmp_path), (codex_model_entry("gpt-5.6-luna"),)
    )

    models = read_codex_account_models(tmp_path, timeout_seconds=8.0)

    assert [model.model for model in models] == ["gpt-5.6-luna"]
    assert not record.exists()


def test_the_accounts_models_are_asked_of_codex_and_kept_when_none_are_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    _serve_models(monkeypatch, stub_bin_dir, codex_model_entry("gpt-6-sol"))

    models = read_codex_account_models(tmp_path, timeout_seconds=8.0)

    assert [model.model for model in models] == ["gpt-6-sol"]
    assert read_codex_model_entries(codex_model_options_path(tmp_path)) == (
        codex_model_entry("gpt-6-sol"),
    )


def test_an_account_whose_codex_does_not_answer_has_no_models_and_keeps_none(
    tmp_path: Path, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", "import sys\nsys.exit(1)\n")

    assert read_codex_account_models(tmp_path, timeout_seconds=8.0) == ()
    assert not codex_model_options_path(tmp_path).exists()


_FAILING_STUB_RECORDING_EACH_RUN = """
import os, sys
with open(os.environ["STUB_CODEX_RUNS"], "a", encoding="utf-8") as f:
    f.write("run\\n")
sys.exit(1)
"""


def test_an_account_whose_codex_failed_is_not_asked_again_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _FAILING_STUB_RECORDING_EACH_RUN)
    runs = tmp_path / "runs.txt"
    monkeypatch.setenv("STUB_CODEX_RUNS", str(runs))
    account_dir = tmp_path / "account"

    first = read_codex_account_models(account_dir, timeout_seconds=8.0)
    second = read_codex_account_models(account_dir, timeout_seconds=8.0)

    assert (first, second) == ((), ())
    assert runs.read_text().splitlines() == ["run"]


def test_an_account_whose_codex_listed_nothing_is_not_asked_again_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    _serve_models(monkeypatch, stub_bin_dir)
    record = tmp_path / "record.jsonl"
    monkeypatch.setenv("STUB_CODEX_RECORD", str(record))
    account_dir = tmp_path / "account"

    read_codex_account_models(account_dir, timeout_seconds=8.0)
    read_codex_account_models(account_dir, timeout_seconds=8.0)

    assert len(record.read_text().splitlines()) == 1


def test_a_list_kept_after_a_failed_probe_is_read(
    tmp_path: Path, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", "import sys\nsys.exit(1)\n")
    read_codex_account_models(tmp_path, timeout_seconds=8.0)
    write_codex_model_entries(
        codex_model_options_path(tmp_path), (codex_model_entry("gpt-6-luna"),)
    )

    models = read_codex_account_models(tmp_path, timeout_seconds=8.0)

    assert [model.model for model in models] == ["gpt-6-luna"]


def test_entries_that_cannot_be_written_leave_nothing_in_the_folder(
    tmp_path: Path,
) -> None:
    path = codex_model_options_path(tmp_path / "account")

    with pytest.raises(TypeError):
        write_codex_model_entries(path, ({"model": object()},))

    assert list(path.parent.iterdir()) == []


def test_an_entry_that_is_not_a_model_is_skipped() -> None:
    models = _models({"displayName": "no id"}, codex_model_entry("gpt-6-sol"))

    assert [model.model for model in models] == ["gpt-6-sol"]


def test_the_small_model_is_the_newest_of_the_smallest_family() -> None:
    models = _models(
        codex_model_entry("gpt-6.2-sol", is_default=True),
        codex_model_entry("gpt-5.9-luna"),
        codex_model_entry("gpt-5.10-luna"),
        codex_model_entry("gpt-5.6-luna"),
    )

    chosen = choose_small_codex_model(models)

    assert chosen is not None and chosen.model == "gpt-5.10-luna"


def test_the_small_model_is_the_newest_across_the_luna_and_mini_families() -> None:
    models = _models(
        codex_model_entry("gpt-6.2-sol", is_default=True),
        codex_model_entry("gpt-5.6-luna"),
        codex_model_entry("gpt-5-mini"),
        codex_model_entry("gpt-5.1-codex-mini"),
    )
    only_mini = _models(
        codex_model_entry("gpt-6.2-sol", is_default=True),
        codex_model_entry("gpt-5.1-codex-mini"),
    )

    chosen = choose_small_codex_model(models)
    chosen_of_mini = choose_small_codex_model(only_mini)

    assert chosen is not None and chosen.model == "gpt-5.6-luna"
    assert chosen_of_mini is not None and chosen_of_mini.model == "gpt-5.1-codex-mini"


def test_the_newest_model_of_a_family_is_found_by_the_family_in_its_id() -> None:
    models = _models(
        codex_model_entry("gpt-6.2-sol", is_default=True),
        codex_model_entry("gpt-6.1-terra"),
        codex_model_entry("gpt-5.6-terra"),
        codex_model_entry("gpt-6-luna"),
    )

    chosen = newest_codex_model_in(models, frozenset({"terra"}))

    assert chosen is not None and chosen.model == "gpt-6.1-terra"
    assert newest_codex_model_in(models, frozenset({"astra"})) is None


def test_an_account_offering_no_small_model_has_none() -> None:
    models = _models(
        codex_model_entry("gpt-6.2-sol", is_default=True),
        codex_model_entry("gpt-6.1-terra"),
    )

    assert choose_small_codex_model(models) is None
    assert choose_small_codex_model(()) is None


def test_a_models_levels_are_the_efforts_it_lists_cheapest_first() -> None:
    models = _models(
        codex_model_entry(
            "gpt-6-sol", efforts=("xhigh", "low", "ultra", "none", "medium")
        )
    )

    assert codex_model_effort_levels(models, "gpt-6-sol") == (
        AIEffort.OFF,
        AIEffort.LOW,
        AIEffort.MEDIUM,
        AIEffort.XHIGH,
    )


def test_the_default_models_levels_are_its_own() -> None:
    models = _models(
        codex_model_entry("gpt-5.6-luna", efforts=("low", "medium")),
        codex_model_entry("gpt-6-sol", efforts=("high", "max"), is_default=True),
    )

    assert codex_model_effort_levels(models, None) == (AIEffort.HIGH, AIEffort.MAX)


def test_a_model_the_account_does_not_list_has_no_known_levels() -> None:
    models = _models(codex_model_entry("gpt-6-sol"))

    assert codex_model_effort_levels(models, "gpt-7-nova") == ()
    assert codex_model_effort_levels(models, None) == ()
