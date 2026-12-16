"""Tests for the agent launch wrapper.

The wrapper sets its own memory-shedding band and records its pid, then execs the
harness named by its FIRST argument with the args mngr appended. We verify the band
classification directly, and the tag+exec+arg-forwarding end to end via a subprocess
with a fake harness binary on PATH (so the real ``execvp`` runs without launching
the real thing). Parametrized over every harness that uses the wrapper, since the
argv[1] form treats them all alike; a bare fake ``codex`` is not an npm install, so
it takes the same plain exec. An npm-installed codex is the exception: a fake npm
layout checks that the wrapper execs its native binary, so the pid earlyoom sheds
maps back to the agent. agy bound to an account that holds a Gemini API key is the
other: a fake account folder checks that the wrapper execs agy on that key.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import agent_oom_launch as wrapper
import pytest
from ai_integration.harnesses.antigravity import runner as agy_runner
from ai_integration.testing import (
    write_agy_gemini_api_key,
    write_agy_gemini_base_url,
    write_agy_sign_in,
)
from oom_priority.ledger import has_pending_shed, read_records
from oom_priority.registry import lookup_agent

_SCRIPT = Path(__file__).parent / "agent_oom_launch.py"

_SHED_HOOK = Path(__file__).parent / "earlyoom_record_shed.py"


def _write_agent_record(
    host_dir: Path, name: str, *, is_worker: bool, labels: dict | None = None
) -> None:
    """Seed the host agent record the identity checks read to classify ``name``."""
    agent_dir = host_dir / "agents" / "id"
    agent_dir.mkdir(parents=True)
    resolved = (
        labels
        if labels is not None
        else ({"agent_created": "true"} if is_worker else {"user_created": "true"})
    )
    (agent_dir / "data.json").write_text(json.dumps({"name": name, "labels": resolved}))


def test_tag_self_classifies_worker_into_the_worker_band(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker (``agent_created`` label) records the worker band; the registry
    entry maps this process's pid back to it as a worker."""
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(tmp_path / "rt"))
    host = tmp_path / "host"
    _write_agent_record(host, "w1", is_worker=True)
    monkeypatch.setenv("MNGR_HOST_DIR", str(host))
    monkeypatch.setenv("MNGR_AGENT_NAME", "w1")

    wrapper._tag_self()

    entry = lookup_agent(os.getpid())
    assert entry is not None
    assert entry["agent_name"] == "w1"
    assert entry["is_worker"] is True


def test_tag_self_records_a_chat_as_non_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat (no ``agent_created`` label) is recorded as a non-worker so the
    kill hook can tell an agent shed from a subprocess shed."""
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(tmp_path / "rt"))
    host = tmp_path / "host"
    _write_agent_record(host, "u1", is_worker=False)
    monkeypatch.setenv("MNGR_HOST_DIR", str(host))
    monkeypatch.setenv("MNGR_AGENT_NAME", "u1")

    wrapper._tag_self()

    entry = lookup_agent(os.getpid())
    assert entry is not None
    assert entry["is_worker"] is False


def test_band_for_pins_the_primary_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The primary (services) agent is pinned to the never-shed PRIMARY_AGENT band,
    ahead of the worker/user classification."""
    host = tmp_path / "host"
    _write_agent_record(
        host,
        "services",
        is_worker=False,
        labels={"is_primary": "true", "user_created": "true"},
    )
    monkeypatch.setenv("MNGR_HOST_DIR", str(host))
    # is_primary wins even though the record also carries user_created.
    assert wrapper._band_for("services") == wrapper.bands.PRIMARY_AGENT


def test_band_for_starts_a_chat_expendable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chat (user_created) launches at the most-expendable chat band, to be
    protected later by live UI engagement -- not at the protected floor."""
    host = tmp_path / "host"
    _write_agent_record(host, "c1", is_worker=False, labels={"user_created": "true"})
    monkeypatch.setenv("MNGR_HOST_DIR", str(host))
    assert wrapper._band_for("c1") == wrapper.bands.CHAT_AGENT_BASE


def test_band_for_puts_workers_and_unidentifiable_agents_in_the_worker_band(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker, and an agent whose record cannot be read to classify it, both
    land at the least-protected agent tier -- we must not shield an agent we
    cannot identify."""
    host = tmp_path / "host"
    _write_agent_record(host, "w1", is_worker=True, labels={"agent_created": "true"})
    monkeypatch.setenv("MNGR_HOST_DIR", str(host))
    assert wrapper._band_for("w1") == wrapper.bands.WORKER_AGENT
    # No record for "ghost" -> unclassifiable -> least protected.
    assert wrapper._band_for("ghost") == wrapper.bands.WORKER_AGENT


def test_tag_self_records_the_agent_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stable agent id is recorded so the prioritizer can resolve the pid by id."""
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(tmp_path / "rt"))
    host = tmp_path / "host"
    _write_agent_record(host, "u1", is_worker=False)
    monkeypatch.setenv("MNGR_HOST_DIR", str(host))
    monkeypatch.setenv("MNGR_AGENT_NAME", "u1")
    monkeypatch.setenv("MNGR_AGENT_ID", "agent-xyz")

    wrapper._tag_self()

    entry = lookup_agent(os.getpid())
    assert entry is not None
    assert entry["agent_id"] == "agent-xyz"


def test_tag_self_noops_without_agent_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No ``MNGR_AGENT_NAME`` -> nothing is recorded (the band check is skipped)."""
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(tmp_path / "rt"))
    monkeypatch.delenv("MNGR_AGENT_NAME", raising=False)

    wrapper._tag_self()

    assert lookup_agent(os.getpid()) is None


_UNSET = "<unset>"


def _fake_harness_dir(
    tmp_path: Path,
    args_out: Path,
    binary: str = "claude",
    *,
    gemini_api_key_out: Path | None = None,
) -> Path:
    """A directory holding a fake ``binary`` that records the args it was exec'd
    with, so the wrapper's real ``execvp`` can be observed without the real harness.
    With ``gemini_api_key_out``, it also records the ``GEMINI_API_KEY`` it was
    exec'd with there, or ``_UNSET`` when it had none."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    fake = bindir / binary
    script = '#!/bin/sh\nprintf "%s\\n" "$@" > ' + str(args_out) + "\n"
    if gemini_api_key_out is not None:
        script += f'printf "%s" "${{GEMINI_API_KEY-{_UNSET}}}" > {gemini_api_key_out}\n'
    fake.write_text(script)
    fake.chmod(0o755)
    return bindir


@pytest.mark.parametrize("binary", ["claude", "codex", "pi", "opencode", "agy"])
def test_wrapper_execs_named_harness_forwarding_args_after_tagging(
    tmp_path: Path, binary: str
) -> None:
    """End to end: the wrapper records its pid, then execs the harness named by its
    first argument with exactly the args after it (the flags mngr splices after the
    command base). argv[1] is consumed, never forwarded."""
    args_out = tmp_path / "harness_args.txt"
    bindir = _fake_harness_dir(tmp_path, args_out, binary)
    runtime = tmp_path / "rt"
    env = {
        **os.environ,
        "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
        "OOM_PRIORITY_RUNTIME_DIR": str(runtime),
        "MNGR_AGENT_NAME": "u1",
    }
    env.pop("MNGR_HOST_DIR", None)  # no host records -> classified as a user agent

    result = subprocess.run(
        [sys.executable, str(_SCRIPT), binary, "--settings", "foo", "--resume", "bar"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert args_out.read_text().splitlines() == ["--settings", "foo", "--resume", "bar"]
    assert "no native codex binary" not in result.stderr
    # The wrapper recorded its own pid (which became the harness's) as agent u1.
    # OOM_PRIORITY_RUNTIME_DIR is the runtime dir itself (the override is used
    # verbatim), so the registry lives directly under it.
    pid_files = list((runtime / "agent_pids").glob("*.json"))
    assert len(pid_files) == 1
    assert json.loads(pid_files[0].read_text())["agent_name"] == "u1"


def test_wrapper_still_execs_harness_when_tagging_fails(tmp_path: Path) -> None:
    """A tagging failure must never block the agent: even when the registry path
    is unwritable, the wrapper still execs the harness with its args."""
    args_out = tmp_path / "harness_args.txt"
    bindir = _fake_harness_dir(tmp_path, args_out)
    # Point the runtime dir under a regular file so the registry mkdir raises.
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    env = {
        **os.environ,
        "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
        "OOM_PRIORITY_RUNTIME_DIR": str(blocker / "rt"),
        "MNGR_AGENT_NAME": "u1",
    }
    env.pop("MNGR_HOST_DIR", None)

    result = subprocess.run(
        [sys.executable, str(_SCRIPT), "claude", "--session-id", "abc"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert args_out.read_text().splitlines() == ["--session-id", "abc"]


def test_wrapper_refuses_with_no_harness_argument(tmp_path: Path) -> None:
    """A misconfigured ``command`` (wrapper with no binary after it) must fail loudly
    rather than exec whatever mngr's first spliced flag happens to be."""
    result = subprocess.run(
        [sys.executable, str(_SCRIPT)],
        env={**os.environ, "OOM_PRIORITY_RUNTIME_DIR": str(tmp_path / "rt")},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 1
    assert "missing harness binary" in result.stderr


_NPM_CODEX_PACKAGE, _NPM_CODEX_TRIPLE = wrapper._CODEX_NATIVE_TARGETS[
    (sys.platform, platform.machine())
]
_NPM_CODEX_NATIVE = f"node_modules/@openai/codex-{_NPM_CODEX_PACKAGE}/vendor/{_NPM_CODEX_TRIPLE}/bin/codex"


def _write_fake_native(native: Path, native_report: Path) -> None:
    """A fake native codex binary that writes its own pid, the codex install
    environment it was given, and its args to ``native_report``."""
    native.parent.mkdir(parents=True)
    native.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$$" "$CODEX_MANAGED_BY_NPM" "$CODEX_MANAGED_PACKAGE_ROOT" "$@"'
        f" > {native_report}\n"
    )
    native.chmod(0o755)


def _fake_npm_codex_install(
    prefix: Path, native_report: Path, native_in_package: str = _NPM_CODEX_NATIVE
) -> Path:
    """A global npm install of codex laid out like the real one, returning its
    package root. ``<prefix>/bin/codex`` links to the package's ``bin/codex.js``,
    which runs the native binary at ``native_in_package`` as a child process, as
    the real entry point does, reporting to ``native_report``."""
    package_root = prefix / "lib" / "node_modules" / "@openai" / "codex"
    native = package_root / native_in_package
    _write_fake_native(native, native_report)
    entry_point = package_root / "bin" / "codex.js"
    entry_point.parent.mkdir(parents=True)
    # The trailing exit keeps the shell from exec'ing its last command in place.
    entry_point.write_text(f'#!/bin/sh\n"{native}" "$@"\nexit $?\n')
    entry_point.chmod(0o755)
    (prefix / "bin").mkdir()
    (prefix / "bin" / "codex").symlink_to(
        Path("..") / "lib" / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
    )
    return package_root


def _npm_codex_launch_env(prefix: Path, runtime: Path, host: Path) -> dict[str, str]:
    """The wrapper's environment for agent ``w1``, with the fake npm install from
    ``prefix`` first on PATH and no inherited codex-install or earlyoom variables."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("CODEX_MANAGED_", "EARLYOOM_"))
    }
    env.update(
        PATH=f"{prefix / 'bin'}{os.pathsep}{os.environ['PATH']}",
        OOM_PRIORITY_RUNTIME_DIR=str(runtime),
        MNGR_HOST_DIR=str(host),
        MNGR_AGENT_NAME="w1",
    )
    return env


def _launch_codex(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_SCRIPT), "codex", "app-server", "--listen", "stdio://"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.parametrize(
    "native_in_package",
    [_NPM_CODEX_NATIVE, f"vendor/{_NPM_CODEX_TRIPLE}/bin/codex"],
    ids=["platform-package", "package-vendor-dir"],
)
def test_a_shed_npm_installed_codex_is_attributed_to_its_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, native_in_package: str
) -> None:
    """The pid earlyoom kills when it sheds a codex agent is the pid the wrapper
    registered, so the kill hook records the shed against that agent and the
    worker report watcher's ledger check sees it."""
    runtime = tmp_path / "rt"
    host = tmp_path / "host"
    _write_agent_record(host, "w1", is_worker=True)
    native_report = tmp_path / "native_report.txt"
    package_root = _fake_npm_codex_install(
        tmp_path / "npm", native_report, native_in_package
    )
    env = _npm_codex_launch_env(tmp_path / "npm", runtime, host)

    launch = _launch_codex(env)
    assert launch.returncode == 0, launch.stderr
    harness_pid, managed_by_npm, managed_package_root, *harness_args = (
        native_report.read_text().splitlines()
    )

    # Shed the running harness as earlyoom does: its kill hook gets the victim's pid.
    subprocess.run(
        [sys.executable, str(_SHED_HOOK)],
        env={
            **env,
            "EARLYOOM_PID": harness_pid,
            "EARLYOOM_UID": "0",
            "EARLYOOM_NAME": "codex",
        },
        check=True,
        timeout=30,
    )

    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(runtime))
    (record,) = read_records()
    assert (record["agent_name"], record["is_worker"]) == ("w1", True)
    assert has_pending_shed("w1")
    assert harness_args == ["app-server", "--listen", "stdio://"]
    assert (managed_by_npm, managed_package_root) == ("1", str(package_root.resolve()))


def test_npm_codex_whose_native_binary_moved_still_launches_through_the_entry_point(
    tmp_path: Path,
) -> None:
    """A codex version that moves the native binary out of the layout the wrapper
    knows must not stop the agent: the wrapper falls back to the npm entry point,
    which launches codex as its child (under a pid the wrapper did not register)."""
    runtime = tmp_path / "rt"
    native_report = tmp_path / "native_report.txt"
    _fake_npm_codex_install(
        tmp_path / "npm",
        native_report,
        native_in_package="node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/codex/codex",
    )

    launch = _launch_codex(
        _npm_codex_launch_env(tmp_path / "npm", runtime, tmp_path / "host")
    )

    assert launch.returncode == 0, launch.stderr
    harness_pid, _, _, *harness_args = native_report.read_text().splitlines()
    assert harness_args == ["app-server", "--listen", "stdio://"]
    registered_pids = [
        int(entry.stem) for entry in (runtime / "agent_pids").glob("*.json")
    ]
    assert len(registered_pids) == 1
    assert int(harness_pid) not in registered_pids
    assert "no native codex binary" in launch.stderr


def test_npm_codex_with_another_platforms_binary_installed_launches_this_machines(
    tmp_path: Path,
) -> None:
    """A package holding another platform's native binary too (an install with
    npm's ``--os``/``--cpu`` overrides) still launches the one for this machine,
    as the entry point would, and registers it."""
    runtime = tmp_path / "rt"
    native_report = tmp_path / "native_report.txt"
    package_root = _fake_npm_codex_install(tmp_path / "npm", native_report)
    other_package, other_triple = next(
        target
        for target in wrapper._CODEX_NATIVE_TARGETS.values()
        if target != (_NPM_CODEX_PACKAGE, _NPM_CODEX_TRIPLE)
    )
    other_report = tmp_path / "other_native_report.txt"
    _write_fake_native(
        package_root
        / f"node_modules/@openai/codex-{other_package}/vendor/{other_triple}/bin/codex",
        other_report,
    )

    launch = _launch_codex(
        _npm_codex_launch_env(tmp_path / "npm", runtime, tmp_path / "host")
    )

    assert launch.returncode == 0, launch.stderr
    assert not other_report.exists()
    harness_pid = int(native_report.read_text().splitlines()[0])
    assert (runtime / "agent_pids" / f"{harness_pid}.json").exists()


_GEMINI_KEY_SETTINGS_JSON = '{"modelProvider":"gemini"}'


def _bind_agy_home(agent_home: Path, account_dir: Path, *, is_relative: bool) -> None:
    """Link ``agent_home``'s agy sign-in to the same path in ``account_dir``, as the
    chat binds an agy agent to its account. The link dangles while the account holds
    no sign-in."""
    token = agent_home / agy_runner.AGY_OAUTH_TOKEN_RELATIVE_PATH
    token.parent.mkdir(parents=True)
    target = account_dir / agy_runner.AGY_OAUTH_TOKEN_RELATIVE_PATH
    token.symlink_to(os.path.relpath(target, token.parent) if is_relative else target)


def _agent_home_bound_to_an_account(
    tmp_path: Path, *, is_relative: bool = False
) -> tuple[Path, Path]:
    """An empty account folder and an agent home bound to it; returns both."""
    account_dir = tmp_path / "accounts" / "g1"
    account_dir.mkdir(parents=True)
    agent_home = tmp_path / "agent-home"
    _bind_agy_home(agent_home, account_dir, is_relative=is_relative)
    return account_dir, agent_home


def _launch_with_home(
    tmp_path: Path,
    binary: str,
    agent_home: Path,
    *,
    ambient_gemini_api_key: str | None,
    mngr_args: tuple[str, ...] | list[str] = ("--resume", "bar"),
) -> tuple[list[str], str]:
    """Run the wrapper for ``binary`` and ``mngr_args`` with ``HOME`` set to
    ``agent_home``; returns the args and the ``GEMINI_API_KEY`` the fake harness was
    exec'd with."""
    args_out = tmp_path / f"{binary}_args.txt"
    gemini_api_key_out = tmp_path / f"{binary}_gemini_api_key.txt"
    bindir = _fake_harness_dir(
        tmp_path, args_out, binary, gemini_api_key_out=gemini_api_key_out
    )
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("GEMINI_API_KEY", "MNGR_HOST_DIR", "MNGR_AGENT_NAME")
    }
    env.update(
        PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}",
        HOME=str(agent_home),
        OOM_PRIORITY_RUNTIME_DIR=str(tmp_path / "rt"),
    )
    if ambient_gemini_api_key is not None:
        env["GEMINI_API_KEY"] = ambient_gemini_api_key

    result = subprocess.run(
        [sys.executable, str(_SCRIPT), binary, *mngr_args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    return args_out.read_text().splitlines(), gemini_api_key_out.read_text()


@pytest.mark.parametrize("is_relative", [False, True], ids=["absolute", "relative"])
def test_agy_bound_to_an_account_on_a_gemini_api_key_runs_on_that_key(
    tmp_path: Path, is_relative: bool
) -> None:
    """The account holds a key and no sign-in: agy is exec'd with the session
    setting that makes it use the key, ahead of mngr's args, and with the key
    exported in place of any ambient one."""
    account_dir, agent_home = _agent_home_bound_to_an_account(
        tmp_path, is_relative=is_relative
    )
    write_agy_gemini_api_key(account_dir, "AIza-account-key-9157")

    args, gemini_api_key = _launch_with_home(
        tmp_path, "agy", agent_home, ambient_gemini_api_key="ambient"
    )

    assert args == ["--settings", _GEMINI_KEY_SETTINGS_JSON, "--resume", "bar"]
    assert gemini_api_key == "AIza-account-key-9157"


@pytest.mark.parametrize(
    ("binary", "key_file_bytes", "has_sign_in"),
    [
        pytest.param(
            "agy", b"AIza-account-key-9158\n", True, id="sign-in-beside-a-key"
        ),
        pytest.param("agy", None, False, id="no-key"),
        pytest.param("agy", b"\xff\xfe-not-utf-8\n", False, id="key-file-not-utf-8"),
        pytest.param("claude", b"AIza-account-key-9160\n", False, id="another-harness"),
    ],
)
def test_a_launch_bound_to_an_account_not_on_a_usable_key_is_unchanged(
    tmp_path: Path, binary: str, key_file_bytes: bytes | None, has_sign_in: bool
) -> None:
    """The launch is mngr's own when the account's Google sign-in outranks its key,
    when it holds no key, when its key file is not UTF-8 (skipped with a warning,
    never a failed launch), and for every harness but agy."""
    account_dir, agent_home = _agent_home_bound_to_an_account(tmp_path)
    if key_file_bytes is not None:
        (account_dir / agy_runner.AGY_GEMINI_API_KEY_FILENAME).write_bytes(
            key_file_bytes
        )
    if has_sign_in:
        write_agy_sign_in(account_dir)

    args, gemini_api_key = _launch_with_home(
        tmp_path, binary, agent_home, ambient_gemini_api_key=None
    )

    assert args == ["--resume", "bar"]
    assert gemini_api_key == _UNSET


def test_agy_whose_home_holds_its_own_sign_in_launches_unchanged(
    tmp_path: Path,
) -> None:
    """A home whose sign-in is a file, not a link to an account, is bound to no
    account, and its own sign-in outranks a key file beside it."""
    agent_home = tmp_path / "agent-home"
    write_agy_sign_in(agent_home)
    write_agy_gemini_api_key(agent_home, "AIza-account-key-9159")

    args, gemini_api_key = _launch_with_home(
        tmp_path, "agy", agent_home, ambient_gemini_api_key=None
    )

    assert args == ["--resume", "bar"]
    assert gemini_api_key == _UNSET


@pytest.mark.parametrize(
    ("endpoint", "exported"),
    [
        pytest.param("http://127.0.0.1:4000/", "http://127.0.0.1:4000", id="named"),
        pytest.param(None, "https://ambient.example.invalid", id="not-named"),
    ],
)
def test_agy_on_a_key_that_names_an_endpoint_is_pointed_at_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    endpoint: str | None,
    exported: str,
) -> None:
    """The account's endpoint replaces an ambient one; an account that names
    none leaves the environment's own in place."""
    account_dir, agent_home = _agent_home_bound_to_an_account(tmp_path)
    write_agy_gemini_api_key(account_dir, "sk-proxy-key-9163")
    if endpoint is not None:
        write_agy_gemini_base_url(account_dir, endpoint)
    monkeypatch.setenv("HOME", str(agent_home))
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://ambient.example.invalid")

    launch = wrapper._agy_gemini_key_launch(["--resume", "bar"])

    assert launch is not None
    _args, env = launch
    assert env["GEMINI_API_KEY"] == "sk-proxy-key-9163"
    assert env["GOOGLE_GEMINI_BASE_URL"] == exported


def test_agy_on_a_key_whose_endpoint_cannot_be_read_launches_with_a_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An endpoint file that is there but unreadable is logged, never a failed launch."""
    account_dir, agent_home = _agent_home_bound_to_an_account(tmp_path)
    write_agy_gemini_api_key(account_dir, "sk-proxy-key-9164")
    (account_dir / agy_runner.AGY_GEMINI_BASE_URL_FILENAME).mkdir()
    monkeypatch.setenv("HOME", str(agent_home))
    monkeypatch.delenv("GOOGLE_GEMINI_BASE_URL", raising=False)

    launch = wrapper._agy_gemini_key_launch(["--resume", "bar"])

    assert launch is not None
    _args, env = launch
    assert env["GEMINI_API_KEY"] == "sk-proxy-key-9164"
    assert "GOOGLE_GEMINI_BASE_URL" not in env
    assert any(
        "could not read the Gemini API key's endpoint" in record.getMessage()
        for record in caplog.records
    )


def test_the_wrappers_gemini_api_key_constants_match_ai_integrations() -> None:
    """The wrapper runs under a plain python3 and cannot import ai_integration, so
    it keeps its own copies of the names agy's key launch depends on."""
    assert (
        wrapper._AGY_GEMINI_API_KEY_FILENAME == agy_runner.AGY_GEMINI_API_KEY_FILENAME
    )
    assert wrapper._GEMINI_API_KEY_ENV_VAR == agy_runner.GEMINI_API_KEY_ENV_VAR
    assert (
        wrapper._AGY_GEMINI_BASE_URL_FILENAME == agy_runner.AGY_GEMINI_BASE_URL_FILENAME
    )
    assert wrapper._GEMINI_BASE_URL_ENV_VAR == agy_runner.GEMINI_BASE_URL_ENV_VAR
    assert wrapper._AGY_GEMINI_KEY_SETTINGS == json.dumps(
        dict(agy_runner.AGY_GEMINI_KEY_SETTINGS), separators=(",", ":")
    )
    assert wrapper._AGY_OAUTH_TOKEN_RELATIVE_PARTS == (
        agy_runner.AGY_OAUTH_TOKEN_RELATIVE_PATH.parts
    )


def test_agy_key_setting_goes_ahead_of_args_without_a_settings_argument() -> None:
    assert wrapper._with_agy_gemini_key_setting(["--resume", "bar"]) == [
        "--settings",
        _GEMINI_KEY_SETTINGS_JSON,
        "--resume",
        "bar",
    ]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        pytest.param(
            ["--settings", '{"a":1}', "--settings", '{"agentMode":"plan"}', "-r"],
            [
                "--settings",
                '{"a":1}',
                "--settings",
                '{"agentMode":"plan","modelProvider":"gemini"}',
                "-r",
            ],
            id="separate-value",
        ),
        pytest.param(
            ['--settings={"a":1}', '--settings={"modelProvider":"google"}', "-r"],
            ['--settings={"a":1}', '--settings={"modelProvider":"gemini"}', "-r"],
            id="equals-value",
        ),
        pytest.param(
            ["--settings", '{"a":1}', '--settings={"b":2}'],
            ["--settings", '{"a":1}', '--settings={"b":2,"modelProvider":"gemini"}'],
            id="mixed-spellings",
        ),
    ],
)
def test_agy_key_setting_merges_into_the_last_settings_argument(
    args: list[str], expected: list[str]
) -> None:
    """agy uses only the last ``--settings``, so the key setting joins that one and
    the wrapper adds no flag of its own."""
    assert wrapper._with_agy_gemini_key_setting(args) == expected


@pytest.mark.parametrize(
    "args",
    [["--settings", "/etc/agy.json"], ["--settings=[1]"]],
    ids=["path", "json-array"],
)
def test_agy_key_setting_goes_ahead_of_a_last_settings_value_that_is_not_an_object(
    args: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    assert wrapper._with_agy_gemini_key_setting(args) == [
        "--settings",
        _GEMINI_KEY_SETTINGS_JSON,
        *args,
    ]
    assert any("not a JSON object" in record.getMessage() for record in caplog.records)


def test_agy_on_a_gemini_api_key_with_mngrs_own_settings_runs_on_that_key(
    tmp_path: Path,
) -> None:
    account_dir, agent_home = _agent_home_bound_to_an_account(tmp_path)
    write_agy_gemini_api_key(account_dir, "AIza-account-key-9162")

    args, gemini_api_key = _launch_with_home(
        tmp_path,
        "agy",
        agent_home,
        ambient_gemini_api_key=None,
        mngr_args=['--settings={"agentMode":"plan"}', "--resume", "bar"],
    )

    assert args == [
        '--settings={"agentMode":"plan","modelProvider":"gemini"}',
        "--resume",
        "bar",
    ]
    assert gemini_api_key == "AIza-account-key-9162"
