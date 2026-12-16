"""The Antigravity usage recorder (``system/scripts/agy_status_line.sh``) against the chat's usage reader.

Runs the real script with a statusLine payload captured from agy 1.5.31 (email removed) on stdin, then reads
what it wrote with the chat's ``read_usage_state``, so the writer and the reader agree on ``usage_state.json``.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from imbue.chat.usage_state import USAGE_STATE_NAME
from imbue.chat.usage_state import label_of_limit
from imbue.chat.usage_state import read_usage_state

_PAYLOAD_FIXTURE = Path(__file__).parent / "statusline_payload_agy_1_5_31.json"


def _find_script() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "system" / "scripts" / "agy_status_line.sh"
        if candidate.is_file():
            return candidate
    raise AssertionError("could not locate system/scripts/agy_status_line.sh from the test file")


def _run(state_dir: Path, payload: str) -> str:
    bash_path = shutil.which("bash")
    assert bash_path is not None
    result = subprocess.run(
        [bash_path, str(_find_script())],
        input=payload,
        capture_output=True,
        text=True,
        env={"PATH": os.environ["PATH"], "MNGR_AGENT_STATE_DIR": str(state_dir)},
        check=True,
    )
    return result.stdout


@pytest.fixture(autouse=True)
def _needs_jq() -> None:
    if shutil.which("jq") is None:
        pytest.skip("jq is required by the script")


def test_a_real_payload_records_the_context_fill_and_the_weekly_quota(tmp_path: Path) -> None:
    assert _run(tmp_path, _PAYLOAD_FIXTURE.read_text()) == ""
    usage = read_usage_state(tmp_path / USAGE_STATE_NAME)
    assert usage is not None
    assert usage.context_used_pct == pytest.approx(3.01171875)
    assert usage.session_cost_usd is None
    assert [(limit.key, limit.used_pct, limit.resets_at) for limit in usage.limits] == [
        ("seven_day", 2.28, 1797907266.0)
    ]
    assert label_of_limit("seven_day") == "Weekly"
    assert usage.observed_at is not None


def test_the_same_figures_again_leave_the_file_and_its_time_alone(tmp_path: Path) -> None:
    payload = _PAYLOAD_FIXTURE.read_text()
    _run(tmp_path, payload)
    path = tmp_path / USAGE_STATE_NAME
    os.utime(path, (1000.0, 1000.0))
    before = path.read_text()
    _run(tmp_path, payload)
    assert (path.read_text(), path.stat().st_mtime) == (before, 1000.0)


def test_new_figures_replace_the_file(tmp_path: Path) -> None:
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    _run(tmp_path, json.dumps(payload))
    payload["context_window"]["used_percentage"] = 41.5
    payload["quota"]["gemini-weekly"]["remaining_fraction"] = 0.2
    _run(tmp_path, json.dumps(payload))
    usage = read_usage_state(tmp_path / USAGE_STATE_NAME)
    assert usage is not None
    assert usage.context_used_pct == 41.5
    assert [limit.used_pct for limit in usage.limits] == [80.0]


@pytest.mark.parametrize(
    ("name", "key"), [("gemini-daily", "1_day"), ("gemini-monthly", "30_day"), ("flash-burst", "flash-burst")]
)
def test_quota_names_map_to_the_meters_keys(tmp_path: Path, name: str, key: str) -> None:
    payload = {"quota": {name: {"remaining_fraction": 0.5, "reset_time": None}}}
    _run(tmp_path, json.dumps(payload))
    usage = read_usage_state(tmp_path / USAGE_STATE_NAME)
    assert usage is not None
    assert [(limit.key, limit.used_pct, limit.resets_at) for limit in usage.limits] == [(key, 50.0, None)]


@pytest.mark.parametrize("payload", ['{"agent_state": "initializing"}', "not json", ""])
def test_a_payload_without_figures_writes_nothing(tmp_path: Path, payload: str) -> None:
    assert _run(tmp_path, payload) == ""
    assert not (tmp_path / USAGE_STATE_NAME).exists()


def _bin_dir_counting_jq(bin_dir: Path, log: Path) -> str:
    """A PATH holding only ``mv`` and a ``jq`` that logs each run to ``log`` before running the real one."""
    jq_path, mv_path, sh_path = shutil.which("jq"), shutil.which("mv"), shutil.which("sh")
    assert jq_path is not None and mv_path is not None and sh_path is not None
    bin_dir.mkdir()
    jq_wrapper = bin_dir / "jq"
    jq_wrapper.write_text(f'#!{sh_path}\necho run >> "{log}"\nexec "{jq_path}" "$@"\n')
    jq_wrapper.chmod(0o755)
    (bin_dir / "mv").symlink_to(mv_path)
    return str(bin_dir)


def test_each_run_spawns_one_jq(tmp_path: Path) -> None:
    # agy fires the script several times a second while it works, so a run costs one jq, changed or not.
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    log = tmp_path / "jq_runs.log"
    bash_path = shutil.which("bash")
    assert bash_path is not None
    env = {"PATH": _bin_dir_counting_jq(tmp_path / "bin", log), "MNGR_AGENT_STATE_DIR": str(state_dir)}
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    runs: list[int] = []
    for used in (3.0, 3.0, 9.0):
        payload["context_window"]["used_percentage"] = used
        subprocess.run([bash_path, str(_find_script())], input=json.dumps(payload), text=True, env=env, check=True)
        runs.append(len(log.read_text().splitlines()))
    assert runs == [1, 2, 3]
    usage = read_usage_state(state_dir / USAGE_STATE_NAME)
    assert usage is not None
    assert usage.context_used_pct == 9.0


def test_two_quotas_on_the_same_window_stay_two_limits(tmp_path: Path) -> None:
    payload = {
        "quota": {
            "gemini-weekly": {"remaining_fraction": 0.5, "reset_time": None},
            "flash-weekly": {"remaining_fraction": 0.25, "reset_time": None},
            "gemini-daily": {"remaining_fraction": 1, "reset_time": None},
            "flash-burst": {"remaining_fraction": 0.9, "reset_time": None},
        }
    }
    _run(tmp_path, json.dumps(payload))
    usage = read_usage_state(tmp_path / USAGE_STATE_NAME)
    assert usage is not None
    # Each shared-window quota keeps its window in its key, so a reader can still place it; a name
    # with no known window stays as agy gives it.
    assert [(limit.key, limit.used_pct) for limit in usage.limits] == [
        ("seven_day:gemini-weekly", 50.0),
        ("seven_day:flash-weekly", 75.0),
        ("1_day", 0.0),
        ("flash-burst", 10.0),
    ]


def test_a_context_change_alone_keeps_the_quotas_stamp(tmp_path: Path) -> None:
    # observed_at says when the quota was learned; the context fill moving does not renew it.
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    _run(tmp_path, json.dumps(payload))
    path = tmp_path / USAGE_STATE_NAME
    stamped = json.loads(path.read_text())
    path.write_text(json.dumps({**stamped, "observed_at": 1000}, separators=(",", ":")))

    payload["context_window"]["used_percentage"] = 41.5
    _run(tmp_path, json.dumps(payload))
    refilled = read_usage_state(path)
    assert refilled is not None
    assert (refilled.context_used_pct, refilled.observed_at) == (41.5, 1000)

    payload["quota"]["gemini-weekly"]["remaining_fraction"] = 0.2
    _run(tmp_path, json.dumps(payload))
    requoted = read_usage_state(path)
    assert requoted is not None and requoted.observed_at is not None
    assert requoted.observed_at > 1000


def test_tmp_files_a_killed_run_left_are_removed(tmp_path: Path) -> None:
    payload = json.loads(_PAYLOAD_FIXTURE.read_text())
    _run(tmp_path, json.dumps(payload))
    path = tmp_path / USAGE_STATE_NAME
    left_behind = tmp_path / f"{USAGE_STATE_NAME}.tmp.12345"
    left_behind.write_text("half written")
    os.utime(left_behind, (1000.0, 1000.0))
    in_flight = tmp_path / f"{USAGE_STATE_NAME}.tmp.67890"
    in_flight.write_text("another run is writing this")
    future = path.stat().st_mtime + 3600
    os.utime(in_flight, (future, future))

    payload["context_window"]["used_percentage"] = 41.5
    _run(tmp_path, json.dumps(payload))
    assert not left_behind.exists()
    assert in_flight.read_text() == "another run is writing this"
    usage = read_usage_state(path)
    assert usage is not None
    assert usage.context_used_pct == 41.5


def test_a_run_cancelled_mid_write_leaves_no_tmp_file(tmp_path: Path) -> None:
    sh_path, jq_path = shutil.which("sh"), shutil.which("jq")
    rm_path, bash_path = shutil.which("rm"), shutil.which("bash")
    assert sh_path is not None and jq_path is not None and rm_path is not None and bash_path is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "jq").symlink_to(jq_path)
    (bin_dir / "rm").symlink_to(rm_path)
    mv = bin_dir / "mv"
    mv.write_text(f'#!{sh_path}\nkill -TERM "$PPID"\nexit 1\n')
    mv.chmod(0o755)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    subprocess.run(
        [bash_path, str(_find_script())],
        input=_PAYLOAD_FIXTURE.read_text(),
        capture_output=True,
        text=True,
        env={"PATH": str(bin_dir), "MNGR_AGENT_STATE_DIR": str(state_dir)},
        check=False,
    )
    assert list(state_dir.iterdir()) == []
