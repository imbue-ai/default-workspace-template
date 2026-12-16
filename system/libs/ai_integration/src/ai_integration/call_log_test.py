import json
import multiprocessing
import os
from decimal import Decimal
from pathlib import Path

import pytest

from ai_integration.ai import complete, run_task
from ai_integration.call_log import (
    CALL_LOG_RETENTION_DAYS,
    MAX_LINE_BYTES,
    CallKind,
    CallLogLine,
    CallLogWriter,
    CallRecord,
    append_line,
    call_log_line,
    resolve_caller,
)
from ai_integration.data_types import AIBilling, AIProvider, AIResult, AIUsage
from ai_integration.errors import (
    NoUsableAccountError,
    ProviderCallError,
    ProviderTimeoutError,
)
from ai_integration.testing import write_ai_accounts, write_stub_executable

_CHATGPT_AUTH = {
    "auth_mode": "chatgpt",
    "OPENAI_API_KEY": None,
    "tokens": {"access_token": "token"},
}

_STUB_CODEX = """
import json, sys
sys.stdin.read()
for event in (
    {"type": "thread.started", "thread_id": "t1"},
    {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "the secret answer"}},
    {"type": "turn.completed", "usage": {"input_tokens": 40, "cached_input_tokens": 10, "output_tokens": 6}},
):
    print(json.dumps(event))
"""

_FAILING_STUB_CODEX = """
import sys
print('{"type":"thread.started","thread_id":"t1"}')
print('{"type":"turn.failed","error":{"message":"unexpected status 401 Unauthorized"}}')
sys.exit(1)
"""

_HANGING_STUB = """
import signal
signal.pause()
"""


def _sign_in_openai(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = write_ai_accounts(tmp_path / "accounts", [("o1", "openai", "OpenAI")])
    (root / "o1" / "auth.json").write_text(json.dumps(_CHATGPT_AUTH))
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))


def _logged(log_dir: Path) -> list[dict[str, object]]:
    return [
        json.loads(line)
        for path in sorted(log_dir.glob("*.jsonl"))
        for line in path.read_text().splitlines()
    ]


def test_a_successful_completion_logs_one_line_naming_its_caller_without_any_text(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
    isolated_call_log_dir: Path,
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _sign_in_openai(tmp_path, monkeypatch)

    result = complete(
        "the secret question",
        system="Answer briefly.",
        timeout_seconds=8.0,
        caller="inbox-digest",
    )

    [line] = _logged(isolated_call_log_dir)
    assert line["caller"] == "inbox-digest"
    assert line["kind"] == "complete"
    assert line["outcome"] == "ok"
    assert line["account_id"] == "o1"
    assert line["provider"] == "openai"
    assert line["billing"] == "subscription"
    assert line["usage"] == {
        "input_uncached": 30,
        "cache_read": 10,
        "cache_write": 0,
        "output": 6,
    }
    assert line["cost_usd"] is None
    assert line["error_class"] is None
    assert line["pid"] == os.getpid()
    assert result.text == "the secret answer"
    raw = (isolated_call_log_dir / os.listdir(isolated_call_log_dir)[0]).read_text()
    assert "secret" not in raw and "Answer briefly" not in raw


def test_a_failed_call_is_logged_as_an_error_and_still_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
    isolated_call_log_dir: Path,
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _FAILING_STUB_CODEX)
    _sign_in_openai(tmp_path, monkeypatch)

    with pytest.raises(ProviderCallError):
        complete(
            "hello",
            system="Answer briefly.",
            timeout_seconds=8.0,
            caller="inbox-digest",
        )

    [line] = _logged(isolated_call_log_dir)
    assert line["outcome"] == "error"
    assert line["error_class"] == "ProviderCallError"
    assert line["account_id"] == "o1"
    assert line["billing"] == "subscription"
    assert line["usage"] is None


def test_a_timed_out_task_is_logged_as_a_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
    isolated_call_log_dir: Path,
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _HANGING_STUB)
    _sign_in_openai(tmp_path, monkeypatch)

    with pytest.raises(ProviderTimeoutError):
        run_task("hello", cwd=tmp_path, timeout_seconds=1.0, caller="nightly-sync")

    [line] = _logged(isolated_call_log_dir)
    assert (line["kind"], line["outcome"], line["caller"]) == (
        "task",
        "timeout",
        "nightly-sync",
    )
    assert line["error_class"] == "ProviderTimeoutError"


def test_a_call_with_no_usable_account_is_logged_too(
    isolated_call_log_dir: Path,
) -> None:
    with pytest.raises(NoUsableAccountError):
        complete("hello", system="Answer briefly.", caller="x")

    [line] = _logged(isolated_call_log_dir)
    assert line["outcome"] == "error"
    assert line["account_id"] is None


def _blocked_log_dir(tmp_path: Path) -> Path:
    """A call log folder that cannot be created: a file stands where its parent should be."""
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("a file where the log folder should be")
    return blocker / "ai_calls"


def test_a_logging_failure_leaves_the_result_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _sign_in_openai(tmp_path, monkeypatch)
    monkeypatch.setenv("AI_CALL_LOG_DIR", str(_blocked_log_dir(tmp_path)))

    first = complete("hello", system="s", timeout_seconds=8.0)
    second = complete("hello", system="s", timeout_seconds=8.0)

    assert first.text == second.text == "the secret answer"


def test_a_writer_warns_once_that_it_cannot_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("AI_CALL_LOG_DIR", str(_blocked_log_dir(tmp_path)))
    writer = CallLogWriter()

    writer.write(CallRecord(kind=CallKind.COMPLETE, caller="x", model=None), None)
    writer.write(
        CallRecord(kind=CallKind.TASK, caller="x", model=None), ValueError("failed")
    )

    assert writer.is_failure_reported
    assert caplog.text.count("could not write the call log") == 1


def test_starting_a_new_day_deletes_the_days_past_retention_and_nothing_else(
    tmp_path: Path,
) -> None:
    kept_names = [
        "2025-11-11.jsonl",
        "2026-12-14.jsonl",
        "notes.txt",
        "2020-01-01.jsonl.bak",
    ]
    for name in ["2025-11-09.jsonl", "2024-03-02.jsonl", *kept_names]:
        (tmp_path / name).write_text("{}\n")
    line = call_log_line(
        CallRecord(kind=CallKind.COMPLETE, caller="retention-test-51402", model=None),
        None,
    )

    append_line(line, log_dir=tmp_path, day="2026-12-15")
    (tmp_path / "2025-11-10.jsonl").write_text("{}\n")
    append_line(line, log_dir=tmp_path, day="2026-12-15")

    # 2025-11-10 is 400 days before 2026-12-15: the oldest day kept. A later write to a day already started deletes nothing.
    assert CALL_LOG_RETENTION_DAYS == 400
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        [*kept_names, "2025-11-10.jsonl", "2026-12-15.jsonl"]
    )


def test_the_caller_falls_back_from_the_parameter_to_the_environment_to_the_script() -> (
    None
):
    env = {"AI_CALLER": "routine:inbox", "SUPERVISOR_PROCESS_NAME": "app-x"}
    script = ["scripts/digest.py"]

    assert resolve_caller("explicit", env, script) == "explicit"
    assert resolve_caller(None, env, script) == "routine:inbox"
    assert (
        resolve_caller(None, {}, script)
        == f"script:{os.path.abspath('scripts/digest.py')}"
    )


def test_a_script_run_from_a_supervised_terminal_is_named_by_its_path_not_the_terminals_program() -> (
    None
):
    # Every process a terminal starts inherits the terminal program's name.
    terminal = {"SUPERVISOR_PROCESS_NAME": "terminal-pty"}

    assert (
        resolve_caller(
            None, terminal, ["/home/user/workspace/data/scripts/sum_receipts.py"]
        )
        == "script:/home/user/workspace/data/scripts/sum_receipts.py"
    )
    # With no script to name (python -c, or no argv at all), the program is all there is to go on.
    assert resolve_caller(None, terminal, ["-c"]) == "terminal-pty"
    assert resolve_caller(None, terminal, []) == "terminal-pty"
    assert resolve_caller(None, {}, ["-c"]) is None


def test_a_line_after_a_torn_write_starts_on_a_line_of_its_own(tmp_path: Path) -> None:
    # A write the disk filling up cut short: part of a line, and no newline.
    (tmp_path / "2026-12-15.jsonl").write_bytes(
        b'{"v": 1, "call_id": "torn-20944", "start'
    )
    line = call_log_line(
        CallRecord(kind=CallKind.COMPLETE, caller="after-the-tear-20944", model=None),
        None,
    )

    append_line(line, log_dir=tmp_path, day="2026-12-15")
    append_line(line, log_dir=tmp_path, day="2026-12-15")

    lines = (tmp_path / "2026-12-15.jsonl").read_bytes().split(b"\n")
    assert lines[0].startswith(b'{"v": 1, "call_id": "torn-20944"')
    assert [json.loads(raw)["caller"] for raw in lines[1:] if raw] == [
        "after-the-tear-20944"
    ] * 2


def test_a_logged_cost_is_a_decimal_written_as_a_json_number() -> None:
    record = CallRecord(kind=CallKind.COMPLETE, caller="x", model=None)
    record.result = AIResult(
        text="t",
        provider=AIProvider.ANTHROPIC,
        account_id="a",
        model="m",
        usage=None,
        billing=AIBilling.API_KEY,
        cost_usd=0.000123,
        raw={},
    )

    raw = call_log_line(record, None)

    assert b'"cost_usd":0.000123' in raw
    assert CallLogLine.model_validate_json(raw).cost_usd == Decimal("0.000123")


def test_a_line_stays_under_the_atomic_write_size_even_with_huge_fields() -> None:
    record = CallRecord(
        kind=CallKind.COMPLETE, caller="c" * 100_000, model="m" * 100_000
    )
    record.result = AIResult(
        text="t" * 100_000,
        provider=AIProvider.OPENAI,
        account_id="a" * 100_000,
        model=None,
        usage=AIUsage(input_tokens=1, output_tokens=2),
        billing=AIBilling.SUBSCRIPTION,
        cost_usd=None,
        raw={"huge": "r" * 100_000},
    )

    line = call_log_line(record, None)

    assert len(line) < MAX_LINE_BYTES
    assert line.endswith(b"\n") and line.count(b"\n") == 1
    assert b"ttt" not in line and b"rrr" not in line


def _append_many(log_dir: str, writer: int, count: int) -> None:
    for index in range(count):
        record = CallRecord(
            kind=CallKind.COMPLETE,
            caller=f"writer-{writer}-" + "x" * 150,
            model=f"model-{index}",
        )
        append_line(
            call_log_line(record, None), log_dir=Path(log_dir), day="2026-12-14"
        )


def test_concurrent_writers_in_several_processes_never_interleave_lines(
    tmp_path: Path,
) -> None:
    writers, per_writer = 6, 300
    context = multiprocessing.get_context("spawn")
    processes = [
        context.Process(target=_append_many, args=(str(tmp_path), writer, per_writer))
        for writer in range(writers)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=120)
        assert process.exitcode == 0

    lines = (tmp_path / "2026-12-14.jsonl").read_bytes().split(b"\n")
    assert lines[-1] == b""
    records = [json.loads(line) for line in lines[:-1]]
    assert len(records) == writers * per_writer
    assert len({record["call_id"] for record in records}) == writers * per_writer
    for writer in range(writers):
        mine = [r for r in records if r["caller"].startswith(f"writer-{writer}-")]
        assert [r["model"] for r in mine] == [
            f"model-{index}" for index in range(per_writer)
        ]
