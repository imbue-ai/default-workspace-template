"""The ``link-sharing`` CLI in a temporary workspace: every command's answer and every refusal."""

import itertools
import json
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest
from share_grants.grants import LINK_SHARING_EXCLUDING_FLAGS
from share_grants.grants import is_link_shareable_app
from share_grants.grants import load_grants

from share_gateway import materials as materials_module
from share_gateway.link_cli import run
from share_gateway.link_events import EVENT_SOURCE
from share_gateway.link_events import LINK_ADMITTED
from share_gateway.link_events import write_link_event
from share_gateway.link_safety import DEFAULT_MONITOR_STATE_PATH
from share_gateway.link_safety import DEFAULT_REVIEWS_DIR
from share_gateway.link_safety import ReviewRecord
from share_gateway.link_safety import load_monitor_state
from share_gateway.link_safety import load_review
from share_gateway.link_safety import save_review
from share_gateway.link_safety import scan

_GRANTS = materials_module.GRANTS_FILE
_NAMED = '[workspace]\nusers = []\nemails = ["bob@example.com"]\nemail_domains = []\n'
_RUNNER = ["from flask import Flask", "", "app = Flask(__name__)", ""]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _app_row(name: str, port: int, extra: str = "") -> str:
    return (
        f'[[apps]]\nname = "{name}"\nurl = "http://localhost:{port}"\nlabel = "{name}-abc123"\n'
        f'display_name = "{name.title()}"\nprogram = "{name}"\n{extra}\n'
    )


def _add_app_source(repo: Path, name: str, port: int) -> None:
    _write(
        repo / f"system/supervisord.conf.d/{name}.conf",
        f'[program:{name}]\ncommand=bash -c "python3 system/scripts/forward_port.py --manifest '
        f'system/apps/{name}/app.toml --url http://localhost:{port} && exec system/apps/{name}/.venv/bin/{name}"\n',
    )
    _write(repo / f"system/apps/{name}/app.toml", f'name = "{name}"\n')
    _write(repo / f"system/apps/{name}/src/{name}/runner.py", "\n".join(_RUNNER) + "\n")


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace with two shareable apps (notes, todo), the terminal (system + critical) and the shell (internal)."""
    repo = tmp_path / "workspace"
    _write(
        repo / "data/.state/apps.toml",
        _app_row("notes", 18001)
        + _app_row("todo", 18002)
        + _app_row("terminal", 18003, "system = true\ncritical = true")
        + _app_row("system_interface", 18000, "internal = true\ncritical = true"),
    )
    for name, port in (("notes", 18001), ("todo", 18002)):
        _add_app_source(repo, name, port)
    _write(repo / str(_GRANTS), _NAMED)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("MNGR_AGENT_STATE_DIR", str(tmp_path / "agents" / "agent-me"))
    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-me")
    monkeypatch.delenv("ROUTINES_RUN_DIR", raising=False)
    monkeypatch.delenv("ROUTINES_ROUTINE_ID", raising=False)
    return repo


def _review(app: str, risk: str = "medium", **overrides: object) -> ReviewRecord:
    result = scan(app)
    fields: dict[str, object] = {
        "app": app,
        "reviewed_at": "2026-12-10T12:00:00Z",
        "code_fingerprint": result.code_fingerprint,
        "signals": result.to_json(),
        "risk": risk,
        "personal_data": ["Nothing of yours"],
        "findings": ["Each visitor's questions spend a little of your AI allowance"],
        "safer_options": [],
        "reviewer": "agent-reviewer",
    }
    fields.update(overrides)
    record = ReviewRecord.from_json(fields)
    save_review(record, DEFAULT_REVIEWS_DIR)
    return record


def _link_open() -> frozenset[str]:
    return load_grants(_GRANTS).link_open_app_names()


def _events(tmp_path: Path) -> list[dict[str, object]]:
    path = tmp_path / "agents" / "agent-me" / "events" / EVENT_SOURCE / "events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _refusal(capsys: pytest.CaptureFixture[str]) -> dict[str, str]:
    captured = capsys.readouterr()
    return json.loads(captured.err)


# --- list ----------------------------------------------------------------------------------------------------------


def test_list_reports_shareability_open_state_and_review(
    workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _review("notes")
    _write(workspace / str(_GRANTS), _NAMED + '\n[services.notes]\nemail_domains = ["*"]\n')
    # A hand-planted wildcard on the terminal opens nothing, and the list says so.
    _write(_GRANTS, _GRANTS.read_text() + '\n[services.terminal]\nemail_domains = ["*"]\n')

    assert run(["list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    by_app = {entry["app"]: entry for entry in listed["apps"]}
    assert listed["is_published"] is False
    notes = by_app["notes"]
    assert (notes["is_link_shareable"], notes["is_link_open"], notes["risk"], notes["review_status"]) == (
        True,
        True,
        "medium",
        "fresh",
    )
    assert notes["is_owner_confirmed"] is False and notes["display_name"] == "Notes"
    assert notes["review_age_days"] >= 0
    assert (by_app["todo"]["is_link_open"], by_app["todo"]["review_status"]) == (False, "missing")
    terminal = by_app["terminal"]
    assert (terminal["is_link_shareable"], terminal["is_link_open"], terminal["has_inert_link_setting"]) == (
        False,
        False,
        True,
    )
    assert "system/critical" in terminal["not_shareable_because"]
    assert "internal" in by_app["system_interface"]["not_shareable_because"]
    assert by_app["system_interface"]["excluding_flags"] == ["internal", "critical"]

    (workspace / "system/apps/notes/src/notes/runner.py").write_text("CHANGED = True\n")
    assert run(["list"]) == 0
    text = capsys.readouterr().out
    assert "OPEN BY LINK" in text and "medium risk" in text and "stale" in text
    assert "cannot be shared by link (system/critical)  (has a link setting that does nothing)" in text
    assert "not shared right now" in text


def test_list_calls_link_shareable_exactly_the_rows_the_shared_rule_allows(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The CLI's ``is_link_shareable`` is the rule the shell's window menu and the gate read, over every combination of
    set, unset and missing flags."""
    rows = ""
    expected: dict[str, bool] = {}
    for index, values in enumerate(
        itertools.product(("true", "false", None), repeat=len(LINK_SHARING_EXCLUDING_FLAGS))
    ):
        flags = {flag: value for flag, value in zip(LINK_SHARING_EXCLUDING_FLAGS, values, strict=True) if value}
        rows += _app_row(f"app-{index}", 9000 + index, "\n".join(f"{flag} = {value}" for flag, value in flags.items()))
        expected[f"app-{index}"] = is_link_shareable_app({flag: value == "true" for flag, value in flags.items()})
    _write(workspace / "data/.state/apps.toml", rows)

    assert run(["list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert {entry["app"]: entry["is_link_shareable"] for entry in listed["apps"]} == expected
    assert sum(expected.values()) == 8


def test_list_without_a_grants_file_shows_everything_closed(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _GRANTS.unlink()
    assert run(["list", "--json"]) == 0
    assert not any(entry["is_link_open"] for entry in json.loads(capsys.readouterr().out)["apps"])


def test_list_reports_a_malformed_grants_file_as_misconfigured(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _GRANTS.write_text("[workspace\n")
    assert run(["list", "--json"]) == 3
    assert _refusal(capsys)["kind"] == "misconfigured"


# --- scan ----------------------------------------------------------------------------------------------------------


def test_scan_prints_the_signals_and_refuses_an_unknown_app(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(["scan", "notes", "--json"]) == 0
    scanned = json.loads(capsys.readouterr().out)
    assert scanned["app"] == "notes" and scanned["is_link_shareable"] is True
    assert scanned["code_fingerprint"].startswith("sha256:")

    assert run(["scan", "notes"]) == 0
    assert "notes" in capsys.readouterr().out

    assert run(["scan", "nope", "--json"]) == 2
    assert _refusal(capsys) == {"error": "no registered app is named 'nope'", "kind": "refused"}


# --- enable --------------------------------------------------------------------------------------------------------


def test_enable_prints_the_warning_records_the_yes_and_opens_only_that_app(
    workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _review("notes")
    _write(materials_module.SHARE_DOMAIN_FILE, "ws.example.test\n")

    assert run(["enable", "notes", "--confirm", "--by", "user:owner"]) == 0
    out = capsys.readouterr().out
    assert "WARNING: anyone who has the link to Notes will be able to get in." in out
    assert "Risk: MEDIUM" in out
    assert "Notes is now open to anyone with its link" in out
    assert "https://notes-abc123.ws.example.test/" in out
    assert "not shared right now" in out

    assert _link_open() == {"notes"}
    grants = load_grants(_GRANTS)
    assert grants.workspace.emails == {"bob@example.com"}
    review = load_review("notes", DEFAULT_REVIEWS_DIR)
    assert review is not None and review.is_owner_confirmed and review.owner_confirmed_risk == "medium"
    [event] = _events(tmp_path)
    assert (event["type"], event["app"], event["by"], event["risk"], event["changed"], event["via"]) == (
        "link_enabled",
        "notes",
        "user:owner",
        "medium",
        True,
        "cli",
    )

    # Idempotent: a second enable changes nothing in the file and says it was already open.
    assert run(["enable", "notes", "--confirm", "--json"]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["changed"] is False and again["is_link_open"] is True
    assert again["share_url"] == "https://notes-abc123.ws.example.test/"
    assert _events(tmp_path)[-1]["by"] == "agent-me"


def test_enable_on_a_never_shared_workspace_says_where_the_link_will_be(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _review("notes", risk="low")
    assert run(["enable", "notes", "--confirm"]) == 0
    out = capsys.readouterr().out
    assert "has never been shared" in out and "workspace-layout list" in out


def test_enable_with_no_grants_file_creates_one_holding_only_that_app(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _GRANTS.unlink()
    _review("todo", risk="low")
    assert run(["enable", "todo", "--confirm", "--json"]) == 0
    assert _link_open() == {"todo"}


@pytest.mark.parametrize(
    ("app", "fragment"),
    [
        ("terminal", "terminal can never be shared by link: it is a workspace system/critical app"),
        ("system_interface", "system_interface can never be shared by link: it is a workspace internal"),
        ("nope", "no registered app is named 'nope'"),
    ],
)
def test_enable_refuses_an_app_that_cannot_be_shared(
    workspace: Path, capsys: pytest.CaptureFixture[str], app: str, fragment: str
) -> None:
    assert run(["enable", app, "--confirm", "--accept-high-risk", "--json"]) == 2
    assert fragment in _refusal(capsys)["error"]
    assert _link_open() == frozenset()


def test_enable_refuses_without_confirm(workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _review("notes")
    assert run(["enable", "notes", "--json"]) == 2
    assert "--confirm" in _refusal(capsys)["error"]
    assert _link_open() == frozenset()
    review = load_review("notes", DEFAULT_REVIEWS_DIR)
    assert review is not None and not review.is_owner_confirmed


def test_enable_refuses_a_missing_or_unreadable_review_and_points_at_the_skill(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(["enable", "notes", "--confirm"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("link-sharing: notes has no safety review.")
    assert "share-app-by-link skill (.agents/skills/share-app-by-link/SKILL.md)" in err

    _write(DEFAULT_REVIEWS_DIR / "notes.json", "{not json")
    assert run(["enable", "notes", "--confirm", "--json"]) == 2
    error = _refusal(capsys)["error"]
    assert "unreadable safety review" in error and "share-app-by-link" in error
    assert _link_open() == frozenset()


def test_enable_refuses_a_stale_review(workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _review("notes")
    (workspace / "system/apps/notes/src/notes/runner.py").write_text("CHANGED = True\n")
    assert run(["enable", "notes", "--confirm", "--json"]) == 2
    error = _refusal(capsys)["error"]
    assert "notes changed since its safety review" in error and "share-app-by-link" in error
    assert _link_open() == frozenset()


def test_enable_refuses_a_review_with_no_source_fingerprint(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    apps_toml = workspace / "data/.state/apps.toml"
    apps_toml.write_text(apps_toml.read_text() + _app_row("elsewhere", 18004))
    review = _review("elsewhere")
    assert review.code_fingerprint == "none"

    assert run(["enable", "elsewhere", "--confirm", "--json"]) == 2

    error = _refusal(capsys)["error"]
    assert "elsewhere has no source tree that can be fingerprinted" in error
    assert "share-app-by-link" in error
    assert _link_open() == frozenset()


def test_enable_refuses_high_risk_without_acceptance_and_opens_with_it(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _review("notes", risk="high", personal_data=["Your email inbox"])
    assert run(["enable", "notes", "--confirm"]) == 2
    captured = capsys.readouterr()
    # The warning is still shown, so the agent can put it in front of the owner.
    assert "Risk: HIGH" in captured.out and "Your email inbox" in captured.out
    assert "--accept-high-risk" in captured.err
    assert _link_open() == frozenset()
    review = load_review("notes", DEFAULT_REVIEWS_DIR)
    assert review is not None and review.owner_confirmed_at is None

    assert run(["enable", "notes", "--confirm", "--accept-high-risk", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["risk"] == "high"
    assert _link_open() == {"notes"}


def test_enable_reports_a_malformed_grants_file_and_opens_nothing(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _review("notes")
    _GRANTS.write_text("[workspace\n")
    assert run(["enable", "notes", "--confirm", "--json"]) == 3
    assert _refusal(capsys)["kind"] == "misconfigured"
    assert _GRANTS.read_text() == "[workspace\n"


# --- disable -------------------------------------------------------------------------------------------------------


def test_disable_closes_only_the_link_keeps_named_people_and_is_idempotent(
    workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _GRANTS.write_text(
        _NAMED
        + '\n[services.notes]\nemails = ["carol@example.com"]\nemail_domains = ["*"]\n'
        + '\n[services.todo]\nemail_domains = ["*"]\n'
    )
    assert run(["disable", "notes", "--by", "user:owner"]) == 0
    assert "notes is no longer open by link" in capsys.readouterr().out
    grants = load_grants(_GRANTS)
    assert grants.link_open_app_names() == {"todo"}
    assert grants.services["notes"].emails == {"carol@example.com"}
    [event] = _events(tmp_path)
    assert (event["type"], event["app"], event["by"], event["risk"]) == ("link_disabled", "notes", "user:owner", None)

    assert run(["disable", "notes", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"app": "notes", "is_link_open": False, "changed": False}
    assert len(_events(tmp_path)) == 1
    # Always allowed, even for an app that cannot be shared or is not registered.
    assert run(["disable", "terminal"]) == 0
    assert "was not open by link; nothing changed" in capsys.readouterr().out


def test_disable_reports_a_malformed_grants_file(workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _GRANTS.write_text("[workspace\n")
    assert run(["disable", "notes", "--json"]) == 3
    assert _refusal(capsys)["kind"] == "misconfigured"


# --- monitor -------------------------------------------------------------------------------------------------------


class _RecordingNotify:
    def __init__(self, answer: bool = True) -> None:
        self.answer = answer
        self.sent: list[tuple[str, str]] = []

    def __call__(self, title: str, message: str) -> bool:
        self.sent.append((title, message))
        return self.answer


def _admit(tmp_path: Path, app: str, user_id: str, email: str) -> None:
    """A link admission as the gateway records it, under another agent's (the services agent's) state dir."""
    events_dir = tmp_path / "agents" / "agent-services" / "events" / EVENT_SOURCE
    write_link_event(events_dir, LINK_ADMITTED, {"app": app, "user_id": user_id, "email": email})


def _monitor(argv: list[str], notify: Callable[[str, str], bool]) -> int:
    return run(["monitor", *argv], notify=notify)


def test_monitor_is_quiet_when_nothing_is_open(workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    notify = _RecordingNotify()
    assert _monitor(["--notify"], notify) == 0
    assert capsys.readouterr().out.startswith("No app is open by link.")
    assert notify.sent == []


def test_monitor_notifies_once_about_new_findings_and_visitors(
    workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    monkeypatch.setenv("ROUTINES_RUN_DIR", str(run_dir))
    # Notes open with a fresh, confirmed review; todo open with none; terminal's wildcard is inert.
    _review("notes", owner_confirmed_at="2026-12-10T13:00:00Z", owner_confirmed_risk="medium")
    _GRANTS.write_text(
        _NAMED + "".join(f'\n[services.{name}]\nemail_domains = ["*"]\n' for name in ("notes", "todo", "terminal"))
    )
    _admit(tmp_path, "notes", "user-new-1", "new@example.com")
    notify = _RecordingNotify()

    assert _monitor(["--notify", "--json"], notify) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["link_open_apps"] == ["notes", "todo"]
    assert [(finding["app"], finding["kind"], finding["is_repeat"]) for finding in report["findings"]] == [
        ("todo", "missing_review", False),
        ("notes", "new_visitors", False),
    ]
    [(title, message)] = notify.sent
    assert title == "Link sharing check"
    assert "todo is open to anyone with its link, but it was never checked for safety" in message
    assert "1 new person came into notes through its link: new@example.com." in message
    assert "To check Notes or Todo again, ask me to share that app by link again." in message
    assert "stop sharing it by link" in message
    assert json.loads((run_dir / "result.json").read_text()) == {"summary": "2 app(s) open by link; 2 new finding(s)."}
    assert load_monitor_state(DEFAULT_MONITOR_STATE_PATH).reported_keys == {"todo:missing"}

    # The next run has nothing new: no notification, the missing review shown as already reported.
    assert _monitor(["--notify"], notify) == 0
    text = capsys.readouterr().out
    assert "nothing new" in text and "(already reported) todo is open" in text
    assert "ask me to share it by link again" in text
    assert len(notify.sent) == 1

    # A code change makes notes' review stale: told once more.
    (workspace / "system/apps/notes/src/notes/runner.py").write_text("CHANGED = True\n")
    assert _monitor(["--notify"], notify) == 0
    assert len(notify.sent) == 2
    assert "notes is open to anyone with its link, and its code changed" in notify.sent[1][1]
    assert "To check Notes again, ask me to share it by link again." in notify.sent[1][1]


def test_monitor_without_notify_reports_but_never_notifies(
    workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _GRANTS.write_text(_NAMED + '\n[services.todo]\nemail_domains = ["*"]\n')
    notify = _RecordingNotify()
    assert _monitor([], notify) == 0
    assert "never checked for safety" in capsys.readouterr().out
    assert notify.sent == []
    # A look without --notify consumes nothing: the routine's next run still reports the finding.
    assert load_monitor_state(DEFAULT_MONITOR_STATE_PATH).reported_keys == frozenset()
    assert _monitor(["--notify"], notify) == 0
    assert len(notify.sent) == 1


def test_monitor_keeps_findings_unreported_when_the_notification_fails(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _GRANTS.write_text(_NAMED + '\n[services.todo]\nemail_domains = ["*"]\n')
    failing = _RecordingNotify(answer=False)
    assert _monitor(["--notify", "--json"], failing) == 4
    assert _refusal(capsys)["kind"] == "unsent"
    assert load_monitor_state(DEFAULT_MONITOR_STATE_PATH).reported_keys == frozenset()

    working = _RecordingNotify()
    assert _monitor(["--notify"], working) == 0
    assert len(working.sent) == 1


def test_monitor_counts_only_visitors_since_its_last_run(
    workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _review("notes", owner_confirmed_at="2026-12-10T13:00:00Z", owner_confirmed_risk="medium")
    _GRANTS.write_text(_NAMED + '\n[services.notes]\nemail_domains = ["*"]\n')
    _admit(tmp_path, "notes", "user-1", "one@example.com")
    notify = _RecordingNotify()
    assert _monitor(["--notify"], notify) == 0
    _admit(tmp_path, "notes", "user-2", "two@example.com")
    assert _monitor(["--notify"], notify) == 0
    assert [message.splitlines()[0] for _title, message in notify.sent] == [
        "1 new person came into notes through its link: one@example.com.",
        "1 new person came into notes through its link: two@example.com.",
    ]
    state = load_monitor_state(DEFAULT_MONITOR_STATE_PATH)
    assert state.last_admission_at is not None
    assert datetime.now(timezone.utc) - state.last_admission_at < timedelta(minutes=1)


def test_monitor_starts_afresh_from_unreadable_state_and_refuses_a_malformed_grants_file(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(DEFAULT_MONITOR_STATE_PATH, "[]")
    _GRANTS.write_text(_NAMED + '\n[services.todo]\nemail_domains = ["*"]\n')
    notify = _RecordingNotify()
    assert _monitor(["--notify"], notify) == 0
    assert len(notify.sent) == 1
    assert "starting the monitor afresh" in capsys.readouterr().err

    _GRANTS.write_text("[workspace\n")
    assert _monitor(["--notify", "--json"], notify) == 3
    assert _refusal(capsys)["kind"] == "misconfigured"
