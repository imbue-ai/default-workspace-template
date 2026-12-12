import json
import os
import stat
import subprocess
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest

from share_gateway.link_safety import ENCRYPTS_DATA
from share_gateway.link_safety import INVITE_OPTION
from share_gateway.link_safety import LinkAdmission
from share_gateway.link_safety import LinkSafetyError
from share_gateway.link_safety import MonitorState
from share_gateway.link_safety import OWNER_CHECKS
from share_gateway.link_safety import READS_CONNECTED_ACCOUNTS
from share_gateway.link_safety import READS_IDENTITY
from share_gateway.link_safety import READS_OUTSIDE_OWN_DATA
from share_gateway.link_safety import RUNS_COMMANDS
from share_gateway.link_safety import ReviewRecord
from share_gateway.link_safety import SANDBOX_OPTION
from share_gateway.link_safety import SENDS_MESSAGES
from share_gateway.link_safety import SOURCE_NOT_FOUND
from share_gateway.link_safety import SPENDS_ON_AI
from share_gateway.link_safety import SPEND_CAP
from share_gateway.link_safety import ScanResult
from share_gateway.link_safety import TAKES_PAYMENTS
from share_gateway.link_safety import USES_OWNER_SECRETS
from share_gateway.link_safety import USES_PERSON_SANDBOX
from share_gateway.link_safety import WRITES_CALENDAR
from share_gateway.link_safety import WRITE_ROUTES_WITHOUT_IDENTITY_CHECK
from share_gateway.link_safety import current_fingerprint
from share_gateway.link_safety import load_monitor_state
from share_gateway.link_safety import load_review
from share_gateway.link_safety import monitor_findings
from share_gateway.link_safety import record_owner_confirmation
from share_gateway.link_safety import save_monitor_state
from share_gateway.link_safety import save_review
from share_gateway.link_safety import scan
from share_gateway.link_safety import status_of
from share_gateway.link_safety import warning_text

_NOW = datetime(2026, 12, 11, 23, 59, tzinfo=timezone.utc)

_CLEAN_RUNNER = [
    "from flask import Flask",
    "",
    "app = Flask(__name__)",
    "",
    "",
    '@app.route("/")',
    "def index() -> str:",
    '    """The page: a note that mentions gmail, stripe and subprocess in prose only."""',
    "    # Comments name services too: latchkey, anthropic, smtplib.",
    '    return "hello"',
    "",
]


def _write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def make_repo(tmp_path: Path, app: str = "demo", source_dir: str = "demo_app", conf_extra: str = "") -> Path:
    """A fake repo with one registered app: its apps.toml row, supervisord program and a clean Flask runner."""
    _write(
        tmp_path / "data/.state/apps.toml",
        [
            "[[apps]]",
            f'name = "{app}"',
            'url = "http://localhost:8123"',
            f'label = "{app}-abc123"',
            f'program = "{app}"',
            "",
            "[[apps]]",
            'name = "terminal"',
            'url = "http://localhost:7681"',
            'label = "terminal-x1"',
            'program = "terminal"',
            "system = true",
            "critical = true",
        ],
    )
    _write(
        tmp_path / f"system/supervisord.conf.d/{app}.conf",
        [
            f"[program:{app}]",
            f'command=bash -c "python3 system/scripts/forward_port.py --manifest system/apps/{source_dir}/app.toml '
            f'--url http://localhost:8123 && {conf_extra}exec system/apps/{source_dir}/.venv/bin/{app}"',
            "directory=/home/user/workspace",
        ],
    )
    _write(tmp_path / f"system/apps/{source_dir}/app.toml", [f'name = "{app}"'])
    _write(tmp_path / f"system/apps/{source_dir}/src/{source_dir}/runner.py", _CLEAN_RUNNER)
    return tmp_path


def _module(repo: Path, name: str, lines: list[str], source_dir: str = "demo_app") -> str:
    relative = f"system/apps/{source_dir}/src/{source_dir}/{name}"
    _write(repo / relative, lines)
    return relative


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


# --- scan ---------------------------------------------------------------------------------------------------------


def test_clean_app_has_no_signals(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    result = scan("demo", repo_root=repo)
    assert result.is_registered
    assert result.is_link_shareable
    assert result.source_dir == "system/apps/demo_app"
    assert result.files_scanned == 1
    assert result.signals == ()
    assert result.code_fingerprint.startswith("sha256:")


def test_flags_make_an_app_not_link_shareable(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    result = scan("terminal", repo_root=repo)
    assert result.flags == {"system": True, "critical": True}
    assert not result.is_link_shareable


@pytest.mark.parametrize(
    ("kind", "line", "label"),
    [
        (READS_CONNECTED_ACCOUNTS, 'ACCOUNTS = ["latchkey", "--account", "me"]', "latchkey"),
        (READS_CONNECTED_ACCOUNTS, 'URL = "https://gmail.googleapis.com/gmail/v1/users/me"', "Google APIs"),
        (READS_CONNECTED_ACCOUNTS, 'TEXTS = "~/Library/Messages/chat.db"', "iMessage"),
        (READS_OUTSIDE_OWN_DATA, 'NOTES = Path("data/memories/notes.md")', "workspace data"),
        (READS_OUTSIDE_OWN_DATA, 'ITEMS = Path("data/.apps/todo/items.json")', "another app's data (todo)"),
        (READS_OUTSIDE_OWN_DATA, "HOME = Path.home()", "home folder"),
        (USES_OWNER_SECRETS, 'KEY_FILE = "data/.secrets/anthropic.env"', "secret store"),
        (SENDS_MESSAGES, 'server = smtplib.SMTP("localhost")', "sends mail or messages"),
        (WRITES_CALENDAR, 'service.events().insert(calendarId="primary", body=event)', "calendar write"),
        (TAKES_PAYMENTS, "stripe.api_key = KEY", "payments"),
        (RUNS_COMMANDS, 'result = subprocess.run(["ls"], check=True)', "subprocess"),
        (SPENDS_ON_AI, "client = anthropic.Anthropic()", "AI service"),
        (READS_IDENTITY, 'HEADER = "X-Imbue-Identity"', "identity header"),
        (OWNER_CHECKS, "allowed = viewer.is_owner", "owner check"),
        (USES_PERSON_SANDBOX, "from person_sandbox import Sandbox", "person_sandbox"),
        (ENCRYPTS_DATA, "from cryptography.hazmat.primitives.ciphers.aead import AESGCM", "encryption"),
        (SPEND_CAP, "DAILY_BUDGET = 100", "limit"),
    ],
)
def test_each_signal_is_detected_with_evidence(tmp_path: Path, kind: str, line: str, label: str) -> None:
    repo = make_repo(tmp_path)
    relative = _module(repo, "feature.py", ['"""A module."""', "", line])
    result = scan("demo", repo_root=repo)
    signal = result.signal(kind)
    assert signal is not None, result.describe()
    assert signal.count == 1
    (evidence,) = signal.evidence
    assert (evidence.path, evidence.line, evidence.text, evidence.label) == (relative, 3, line, label)
    assert f"{relative}:3:" in result.describe()


def test_own_data_folder_is_not_outside_data(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    _module(repo, "store.py", ['ROOT = Path("data/.apps/demo/items.json")'])
    assert scan("demo", repo_root=repo).signal(READS_OUTSIDE_OWN_DATA) is None


def test_secret_files_handed_over_at_start_are_evidence_from_the_program(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, conf_extra="python3 system/scripts/with_secrets.py data/.secrets/stripe.env -- ")
    signal = scan("demo", repo_root=repo).signal(USES_OWNER_SECRETS)
    assert signal is not None
    (evidence,) = signal.evidence
    assert (evidence.path, evidence.line, evidence.text) == (
        "system/supervisord.conf.d/demo.conf",
        2,
        "data/.secrets/stripe.env",
    )


def test_write_route_without_identity_check_is_flagged_and_one_with_it_is_not(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    relative = _module(
        repo,
        "routes.py",
        [
            '@app.route("/items", methods=["GET", "POST"])',
            "def add_item() -> str:",
            '    return "ok"',
            "",
            '@app.delete("/items/<item_id>")',
            "def delete_item(item_id: str) -> str:",
            "    store.delete(item_id, current_viewer().key)",
            '    return "ok"',
            "",
            '@app.route("/items")',
            "def list_items() -> str:",
            '    return "ok"',
        ],
    )
    signal = scan("demo", repo_root=repo).signal(WRITE_ROUTES_WITHOUT_IDENTITY_CHECK)
    assert signal is not None
    (evidence,) = signal.evidence
    assert (evidence.path, evidence.line, evidence.label) == (relative, 1, "POST add_item")
    assert signal.note == ""


def test_write_route_note_points_at_identity_read_elsewhere(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    _module(repo, "routes.py", ['@app.post("/x")', "def x() -> str:", '    return "ok"'])
    _module(repo, "who.py", ['HEADER = "X-Imbue-Identity"'])
    signal = scan("demo", repo_root=repo).signal(WRITE_ROUTES_WITHOUT_IDENTITY_CHECK)
    assert signal is not None
    assert "before_request" in signal.note


def test_javascript_server_write_route_is_flagged(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    relative = "system/apps/demo_app/server/index.js"
    _write(
        repo / relative, ["const app = express();", "app.post('/notes', (req, res) => {", "  res.send('ok');", "});"]
    )
    signal = scan("demo", repo_root=repo).signal(WRITE_ROUTES_WITHOUT_IDENTITY_CHECK)
    assert signal is not None
    assert [(item.path, item.line, item.label) for item in signal.evidence] == [(relative, 2, "POST route")]


def test_docstrings_comments_raises_browser_assets_and_tests_are_not_scanned(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    _module(
        repo,
        "notes.py",
        [
            '"""Reads Gmail through latchkey and pays with Stripe."""',
            "",
            "",
            "def f() -> None:",
            '    """Calls anthropic via subprocess."""',
            "    # gmail, stripe",
            '    raise ValueError("Gmail could not be reached")',
        ],
    )
    _write(
        repo / "system/apps/demo_app/src/demo_app/assets/app.js", ["fetch('https://api.stripe.com'); sendMessage();"]
    )
    _module(repo, "notes_test.py", ["import subprocess"])
    _write(repo / "system/apps/demo_app/test_demo_ratchets.py", ["import anthropic"])
    result = scan("demo", repo_root=repo)
    assert result.signals == (), result.describe()


def test_source_dir_found_by_app_toml_name_when_the_program_has_no_manifest(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    _write(repo / "system/supervisord.conf.d/demo.conf", ["[program:demo]", "command=bash system/scripts/run_demo.sh"])
    result = scan("demo", repo_root=repo)
    assert result.source_dir == "system/apps/demo_app"
    assert result.source_dir_found_by == "an app.toml naming the app"


def test_source_dir_found_by_path_in_command(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    (repo / "system/apps/demo_app/app.toml").unlink()
    result = scan("demo", repo_root=repo)
    assert result.source_dir == "system/apps/demo_app"
    assert result.source_dir_found_by == "a system/apps path in its supervisord command"


def test_unfindable_or_empty_source_is_a_concern(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    _write(
        repo / "data/.state/apps.toml",
        ["[[apps]]", 'name = "elsewhere"', 'url = "http://localhost:9"', 'label = "e-1"', 'program = "nowhere"'],
    )
    missing = scan("elsewhere", repo_root=repo)
    assert missing.source_dir is None
    assert missing.signal(SOURCE_NOT_FOUND) is not None
    assert missing.code_fingerprint == "none"

    repo2 = make_repo(tmp_path / "second")
    (repo2 / "system/apps/demo_app/src/demo_app/runner.py").unlink()
    empty = scan("demo", repo_root=repo2)
    assert empty.files_scanned == 0
    assert empty.signal(SOURCE_NOT_FOUND) is not None


def test_scan_round_trips_through_json(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    _module(repo, "feature.py", ["import subprocess", 'HEADER = "X-Imbue-Identity"'])
    result = scan("demo", repo_root=repo)
    again = ScanResult.from_json(json.loads(json.dumps(result.to_json())))
    assert again.to_json() == result.to_json()
    assert again.kinds() == {RUNS_COMMANDS, READS_IDENTITY}


# --- fingerprint --------------------------------------------------------------------------------------------------


def test_fingerprint_changes_with_code_but_not_with_docs_or_tests(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    first = scan("demo", repo_root=repo).code_fingerprint
    _write(repo / "system/apps/demo_app/README.md", ["# Demo"])
    _module(repo, "runner_test.py", ["def test_x() -> None:", "    assert True"])
    assert scan("demo", repo_root=repo).code_fingerprint == first
    _module(repo, "runner.py", [*_CLEAN_RUNNER, "EXTRA = 1"])
    changed = scan("demo", repo_root=repo).code_fingerprint
    assert changed != first


def test_fingerprint_in_git_ignores_ignored_files_and_survives_commit(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    _git(repo, "init", "-q")
    _write(repo / "system/apps/demo_app/.gitignore", ["data/", ".venv/"])
    _write(repo / "system/apps/demo_app/.venv/lib/x.py", ["import subprocess"])
    _write(repo / "system/apps/demo_app/data/notes.txt", ["one"])
    before_commit = scan("demo", repo_root=repo)
    assert before_commit.signal(RUNS_COMMANDS) is None
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    assert scan("demo", repo_root=repo).code_fingerprint == before_commit.code_fingerprint
    _write(repo / "system/apps/demo_app/data/notes.txt", ["two"])
    assert scan("demo", repo_root=repo).code_fingerprint == before_commit.code_fingerprint
    _module(repo, "extra.py", ["X = 1"])
    assert scan("demo", repo_root=repo).code_fingerprint != before_commit.code_fingerprint


def test_fingerprint_changes_with_a_declared_local_path_dependency(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    _write(
        repo / "system/apps/demo_app/pyproject.toml",
        [
            "[tool.uv.sources]",
            'person-sandbox = { path = "../../libs/person_sandbox" }',
        ],
    )
    dependency = repo / "system/libs/person_sandbox"
    _write(dependency / "src/person_sandbox/store.py", ["VERSION = 1"])
    first = scan("demo", repo_root=repo).code_fingerprint

    _write(dependency / "README.md", ["# Person sandbox"])
    _write(dependency / "src/person_sandbox/store_test.py", ["def test_store():", "    pass"])
    assert scan("demo", repo_root=repo).code_fingerprint == first

    _write(dependency / "src/person_sandbox/store.py", ["VERSION = 2"])
    assert scan("demo", repo_root=repo).code_fingerprint != first


# --- review records -----------------------------------------------------------------------------------------------


def make_review(result: ScanResult, risk: str = "high", **overrides: object) -> ReviewRecord:
    fields: dict[str, object] = {
        "app": result.app,
        "reviewed_at": _NOW,
        "code_fingerprint": result.code_fingerprint,
        "signals": result.to_json(),
        "risk": risk,
        "personal_data": ["Your Slack messages and to-do list"],
        "findings": ["Anyone can delete items"],
        "safer_options": ["Show visitors a read-only copy"],
        "reviewer": "agent-e",
    }
    fields.update(overrides)
    return ReviewRecord.from_json(
        {key: value.isoformat() if isinstance(value, datetime) else value for key, value in fields.items()}
    )


def test_review_round_trips_with_owner_only_mode(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    reviews_dir = tmp_path / "reviews"
    record = make_review(scan("demo", repo_root=repo))
    path = save_review(record, reviews_dir)
    assert path == reviews_dir / "demo.json"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(reviews_dir).st_mode) == 0o700
    loaded = load_review("demo", reviews_dir)
    assert loaded is not None
    assert loaded.to_json() == record.to_json()
    stored = json.loads(path.read_text())
    assert stored["reviewed_at"] == "2026-12-11T23:59:00Z"
    assert stored["owner_confirmed_at"] is None
    assert set(stored) == {
        "app",
        "reviewed_at",
        "code_fingerprint",
        "signals",
        "risk",
        "personal_data",
        "findings",
        "safer_options",
        "reviewer",
        "owner_confirmed_at",
        "owner_confirmed_risk",
    }


def test_load_review_missing_malformed_and_mismatched(tmp_path: Path) -> None:
    assert load_review("demo", tmp_path) is None
    (tmp_path / "demo.json").write_text("{not json")
    with pytest.raises(LinkSafetyError):
        load_review("demo", tmp_path)
    (tmp_path / "demo.json").write_text(json.dumps({"app": "demo", "risk": "extreme"}))
    with pytest.raises(LinkSafetyError):
        load_review("demo", tmp_path)
    repo = make_repo(tmp_path / "repo")
    save_review(make_review(scan("demo", repo_root=repo)), tmp_path / "other")
    (tmp_path / "other" / "demo.json").rename(tmp_path / "other" / "todo.json")
    with pytest.raises(LinkSafetyError):
        load_review("todo", tmp_path / "other")
    with pytest.raises(LinkSafetyError):
        load_review("../secrets", tmp_path)


def test_status_of_reports_missing_fresh_and_stale(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    reviews_dir = tmp_path / "reviews"
    assert status_of(load_review("demo", reviews_dir), current_fingerprint("demo", repo)) == "missing"
    save_review(make_review(scan("demo", repo_root=repo)), reviews_dir)
    assert status_of(load_review("demo", reviews_dir), current_fingerprint("demo", repo)) == "fresh"
    _module(repo, "runner.py", [*_CLEAN_RUNNER, "CHANGED = True"])
    assert status_of(load_review("demo", reviews_dir), current_fingerprint("demo", repo)) == "stale"


def test_review_goes_stale_when_only_the_launch_configuration_changes(
    tmp_path: Path,
) -> None:
    repo = make_repo(tmp_path)
    reviews_dir = tmp_path / "reviews"
    save_review(make_review(scan("demo", repo_root=repo)), reviews_dir)

    conf = repo / "system/supervisord.conf.d/demo.conf"
    conf.write_text(conf.read_text().replace("exec ", "env FEATURE=on exec "))

    assert status_of(load_review("demo", reviews_dir), current_fingerprint("demo", repo)) == "stale"


def test_owner_confirmation_is_recorded_only_for_the_shown_risk_on_fresh_code(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    reviews_dir = tmp_path / "reviews"
    result = scan("demo", repo_root=repo)
    with pytest.raises(LinkSafetyError, match="no safety review"):
        record_owner_confirmation("demo", "high", result.code_fingerprint, _NOW, reviews_dir)
    save_review(make_review(result, risk="medium"), reviews_dir)
    with pytest.raises(LinkSafetyError, match="medium risk"):
        record_owner_confirmation("demo", "low", result.code_fingerprint, _NOW, reviews_dir)
    with pytest.raises(LinkSafetyError, match="changed"):
        record_owner_confirmation("demo", "medium", "sha256:other", _NOW, reviews_dir)

    confirmed = record_owner_confirmation("demo", "medium", result.code_fingerprint, _NOW, reviews_dir)
    assert confirmed.is_owner_confirmed
    loaded = load_review("demo", reviews_dir)
    assert loaded is not None
    assert loaded.owner_confirmed_at == _NOW
    assert loaded.owner_confirmed_risk == "medium"
    loaded.risk = "high"
    assert not loaded.is_owner_confirmed


# --- warning ------------------------------------------------------------------------------------------------------


def test_warning_names_risk_personal_data_and_safer_options(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    record = make_review(scan("demo", repo_root=repo))
    text = warning_text(record, "Notes")
    assert "WARNING: anyone who has the link to Notes will be able to get in." in text
    assert "Risk: HIGH." in text
    assert "What a stranger with the link could see:\n  - Your Slack messages and to-do list" in text
    assert "  - Anyone can delete items" in text
    safer = text.split("Safer ways to share it:\n", 1)[1]
    assert safer.startswith(f"  - {SANDBOX_OPTION}\n  - {INVITE_OPTION}\n  - Show visitors a read-only copy")
    assert "turn the link off at any time" in text
    assert "a live connection that is already open may last until it closes" in text


def test_warning_with_nothing_personal_says_so_and_does_not_repeat_standard_options(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    record = make_review(
        scan("demo", repo_root=repo), risk="low", personal_data=[], findings=[], safer_options=[SANDBOX_OPTION]
    )
    text = warning_text(record)
    assert "  - Nothing personal of yours was found." in text
    assert "Other risks" not in text
    assert text.count(SANDBOX_OPTION) == 1
    assert "WARNING: anyone who has the link to demo" in text


# --- monitoring ---------------------------------------------------------------------------------------------------


def _confirmed(result: ScanResult) -> ReviewRecord:
    return make_review(result, owner_confirmed_at=_NOW.isoformat(), owner_confirmed_risk="high")


def test_monitor_is_quiet_for_a_fresh_confirmed_unchanged_app(tmp_path: Path) -> None:
    result = scan("demo", repo_root=make_repo(tmp_path))
    findings, state = monitor_findings(
        ["demo"], {"demo": _confirmed(result)}, {"demo": result}, [], MonitorState(None, ())
    )
    assert findings == []
    assert state.reported_keys == frozenset()


def test_monitor_reports_missing_stale_and_unconfirmed_reviews(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    result = scan("demo", repo_root=repo)
    findings, _ = monitor_findings(["demo"], {}, {"demo": result}, [], MonitorState(None, ()))
    assert [finding.kind for finding in findings] == ["missing_review"]
    assert "never checked for safety" in findings[0].message
    assert "turn off link sharing for demo" in findings[0].message

    unconfirmed, _ = monitor_findings(
        ["demo"], {"demo": make_review(result)}, {"demo": result}, [], MonitorState(None, ())
    )
    assert [finding.kind for finding in unconfirmed] == ["unconfirmed_review"]

    _module(repo, "runner.py", [*_CLEAN_RUNNER, "CHANGED = True"])
    stale, _ = monitor_findings(
        ["demo"], {"demo": _confirmed(result)}, {"demo": scan("demo", repo_root=repo)}, [], MonitorState(None, ())
    )
    assert [finding.kind for finding in stale] == ["stale_review"]
    assert "code changed since its safety review on 2026-12-11" in stale[0].message


def test_monitor_reports_signals_newly_worse(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    _module(repo, "who.py", ['HEADER = "X-Imbue-Identity"'])
    baseline = scan("demo", repo_root=repo)
    (repo / "system/apps/demo_app/src/demo_app/who.py").unlink()
    _module(repo, "mail.py", ["server = smtplib.SMTP('localhost')"])
    now = scan("demo", repo_root=repo)
    findings, _ = monitor_findings(["demo"], {"demo": _confirmed(baseline)}, {"demo": now}, [], MonitorState(None, ()))
    assert [finding.kind for finding in findings] == ["stale_review", "signals_worse"]
    worse = findings[1].message
    assert "may send email or messages" in worse
    assert "no longer: reads who each visitor is" in worse


def test_monitor_treats_a_clean_scan_as_a_baseline_for_new_concerns(
    tmp_path: Path,
) -> None:
    repo = make_repo(tmp_path)
    baseline = scan("demo", repo_root=repo)
    assert baseline.kinds() == frozenset()
    _module(repo, "mail.py", ["server = smtplib.SMTP('localhost')"])

    findings, _ = monitor_findings(
        ["demo"],
        {"demo": _confirmed(baseline)},
        {"demo": scan("demo", repo_root=repo)},
        [],
        MonitorState(None, ()),
    )

    assert [finding.kind for finding in findings] == [
        "stale_review",
        "signals_worse",
    ]


def test_monitor_counts_new_visitors_once_and_marks_repeats(tmp_path: Path) -> None:
    result = scan("demo", repo_root=make_repo(tmp_path))
    old = LinkAdmission("demo", "user:1", "old@example.com", _NOW - timedelta(days=2))
    new_a = LinkAdmission("demo", "user:2", "a@example.com", _NOW - timedelta(hours=2))
    new_b = LinkAdmission("demo", "user:3", "b@example.com", _NOW - timedelta(hours=1))
    gone = LinkAdmission("closed-app", "user:4", "", _NOW)
    last = MonitorState(_NOW - timedelta(days=1), ())
    findings, state = monitor_findings(["demo"], {}, {"demo": result}, [old, new_a, new_b, gone], last)
    visitors = [finding for finding in findings if finding.kind == "new_visitors"]
    assert [finding.message for finding in visitors] == [
        "1 new person came into closed-app through its link: user:4. Its link is closed now.",
        "2 new people came into demo through its link: a@example.com, b@example.com.",
    ]
    assert state.last_admission_at == _NOW
    assert state.reported_keys == {"demo:missing"}

    again, next_state = monitor_findings(["demo"], {}, {"demo": result}, [old, new_a, new_b, gone], state)
    assert [(finding.kind, finding.is_repeat) for finding in again] == [("missing_review", True)]
    assert next_state.last_admission_at == _NOW


def test_monitor_without_a_scan_reports_only_a_missing_review() -> None:
    findings, _ = monitor_findings(["demo"], {}, {}, [], MonitorState(None, ()))
    assert [finding.kind for finding in findings] == ["missing_review"]


def test_monitor_state_round_trips_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "state" / "monitor.json"
    assert load_monitor_state(path).last_admission_at is None
    save_monitor_state(MonitorState(_NOW, ["demo:missing"]), path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    loaded = load_monitor_state(path)
    assert loaded.last_admission_at == _NOW
    assert loaded.reported_keys == {"demo:missing"}
    path.write_text("[]")
    with pytest.raises(LinkSafetyError):
        load_monitor_state(path)
