"""A visiting agent end to end: the served helper joins through the gateway and works through it.

The gateway app is served on loopback (no caddy, no relay), and the helper,
run under node exactly as an agent would run it, joins with a minted code,
runs a command, reads and writes files with nothing but its admission token,
and is shut out the moment the grant is revoked. A second join from the same
machine adds to the access the first gave, and an owner's change to an agent's
apps reaches the helper with no new invite. The share's HTTPS origins do
not exist here, which the helper never notices for the gateway's own routes: it
keeps talking to the address it joined at. An app's origin is never reached, so
a request to an app ends as "could not reach" once the helper has decided to
send it.
"""

import json
import os
import shutil
import stat
import subprocess
from collections.abc import Generator
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest
from share_grants.agent_grants import load_agent_grants

from share_gateway.agent_access import AgentAccessPaths
from share_gateway.agent_access import LastSeenStore
from share_gateway.agent_access import cancel_invite
from share_gateway.agent_access import edit_grant_apps
from share_gateway.agent_access import mint_invite
from share_gateway.agent_access import revoke
from share_gateway.agent_orientation import HELPER_PATH
from share_gateway.agent_routes import AgentAccessContext
from share_gateway.agent_workspace import WorkspaceCoordinates
from share_gateway.caddyfile import RegisteredApp
from share_gateway.request_handler import SilentRequestHandler
from share_gateway.testing import build_agent_test_app
from share_gateway.testing import make_workspace_repo
from share_gateway.testing import serve_wsgi

_DOMAIN = "alpha.7f3a.us1.example.test"
_AUTH_LABEL = "auth-e2ee2ee2"
_HOST_ID = "host-" + "e" * 32
_PRIMER = "# {{workspace_name}}\n{{skills_table}}\n{{apps_table}}\n{{connected_accounts}}\n{{changes}}\n"
_INVITE = "Join {{auth_origin}} with {{code}}\n"
_EXIT_REVOKED = 77
_EXIT_USAGE = 64


def _require_node() -> None:
    if shutil.which("node") is None:
        pytest.skip("the visiting-agent end-to-end test needs node")


@contextmanager
def _gateway(tmp_path: Path, repo: Path, paths: AgentAccessPaths) -> Generator[str, None, None]:
    apps = [
        RegisteredApp("system_interface", "system_interface-sh000000", "127.0.0.1", 8000, is_grantable=False),
        RegisteredApp("chat", "chat-ch000000", "127.0.0.1", 8010, is_grantable=True),
        RegisteredApp("files", "files-fi000000", "127.0.0.1", 8300, is_grantable=True),
    ]
    share_grants = tmp_path / "share_grants.toml"
    share_grants.write_text("[workspace]\nusers = []\nemails = []\nemail_domains = []\n")
    context = AgentAccessContext(
        paths=paths,
        coordinates=WorkspaceCoordinates(
            host_id=_HOST_ID,
            workspace_id="agent-" + "f" * 32,
            display_name="E2E Lab",
        ),
        repo_root=repo,
        environ={},
        last_seen=LastSeenStore(tmp_path / "state" / "last_seen.json"),
        skills_cache_path=tmp_path / "state" / "skills_index.json",
        now=lambda: datetime.now(timezone.utc),
    )
    app = build_agent_test_app(
        context, apps, share_grants, _DOMAIN, _AUTH_LABEL, "e2e-signing-secret-long-enough-for-hs256-use"
    )
    # Served as the runner serves it, so a command's stream goes out in chunks here as it does in a workspace.
    with serve_wsgi(app, request_handler=SilentRequestHandler, is_threaded=True) as origin:
        yield origin


def _wsvisit(
    state_dir: Path, arguments: Sequence[str], stdin_bytes: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["node", str(HELPER_PATH), *arguments],
        input=stdin_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
        check=False,
        env={**os.environ, "WSVISIT_STATE_DIR": str(state_dir)},
    )


def _agent_access_paths(tmp_path: Path) -> AgentAccessPaths:
    return AgentAccessPaths(
        grants_path=tmp_path / "agent_access" / "grants.toml",
        invites_path=tmp_path / "agent_access" / "invites.toml",
        events_dir=tmp_path / "events",
    )


def _agent_state_dir(tmp_path: Path) -> Path:
    state_dir = tmp_path / "agent_state"
    state_dir.mkdir(mode=0o700)
    return state_dir


def _join(state_dir: Path, gateway_origin: str, paths: AgentAccessPaths, scope: "str | list[str]", name: str) -> str:
    """Join through the helper with a freshly minted invite of ``scope``; answers what the helper said on stderr."""
    minted = mint_invite(paths, scope, "user:owner", "", None, datetime.now(timezone.utc), via="test")
    joined = _wsvisit(state_dir, ["join", gateway_origin, minted.code, *(["--name", name] if name else [])])
    assert joined.returncode == 0, joined.stderr.decode()
    return joined.stderr.decode()


def _stored_access(state_dir: Path) -> dict[str, object]:
    return json.loads((state_dir / _DOMAIN / "config.json").read_text())


@pytest.mark.timeout(60)
@pytest.mark.parametrize(
    ("first_scope", "second_scope", "merged_scope", "merged_words"),
    [
        (["chat"], ["files"], ["chat", "files"], "these apps: chat, files"),
        (["chat"], "workspace", "workspace", "the whole workspace"),
        ("workspace", ["chat"], "workspace", "the whole workspace"),
    ],
)
def test_a_second_join_from_the_same_machine_adds_to_the_access_it_had(
    tmp_path: Path,
    first_scope: "str | list[str]",
    second_scope: "str | list[str]",
    merged_scope: "str | list[str]",
    merged_words: str,
) -> None:
    _require_node()
    repo = make_workspace_repo(tmp_path, _PRIMER, _INVITE)
    paths = _agent_access_paths(tmp_path)
    state_dir = _agent_state_dir(tmp_path)

    with _gateway(tmp_path, repo, paths) as gateway_origin:
        first_said = _join(state_dir, gateway_origin, paths, first_scope, "e2e agent")
        assert "this machine had already joined" not in first_said
        first = _stored_access(state_dir)

        second_said = _join(state_dir, gateway_origin, paths, second_scope, "")
        assert f"wsvisit: your access now covers {merged_words} (this machine had already joined" in second_said
        assert "joined E2E Lab as e2e agent" in second_said
        second = _stored_access(state_dir)
        assert second["agent_id"] == first["agent_id"] and second["scope"] == merged_scope
        assert second["token"] != first["token"]

        me = _wsvisit(state_dir, ["me"])
        assert me.returncode == 0, me.stderr.decode()
        assert json.loads(me.stdout.decode())["scope"] == merged_scope
        (grant,) = load_agent_grants(paths.grants_path)
        assert grant.scope == merged_scope and grant.name == "e2e agent" and grant.agent_id == first["agent_id"]

        ran = _wsvisit(state_dir, ["run", "--", "echo", "inside"])
        if merged_scope == "workspace":
            assert ran.returncode == 0 and ran.stdout.decode() == "inside\n", ran.stderr.decode()
        else:
            assert ran.returncode == _EXIT_USAGE and "named apps only" in ran.stderr.decode()


@pytest.mark.timeout(60)
def test_an_owners_change_to_an_agents_apps_reaches_the_helper_with_no_new_invite(tmp_path: Path) -> None:
    _require_node()
    repo = make_workspace_repo(tmp_path, _PRIMER, _INVITE)
    paths = _agent_access_paths(tmp_path)
    state_dir = _agent_state_dir(tmp_path)
    grantable = ["chat", "files"]

    with _gateway(tmp_path, repo, paths) as gateway_origin:
        _join(state_dir, gateway_origin, paths, ["chat"], "e2e agent")
        agent_id = str(_stored_access(state_dir)["agent_id"])
        token = _stored_access(state_dir)["token"]

        not_available = _wsvisit(state_dir, ["skills"])
        assert not_available.returncode == 0, not_available.stderr.decode()
        assert "not available with app access" in not_available.stdout.decode()
        assert "build-app" not in not_available.stdout.decode()
        no_changes = _wsvisit(state_dir, ["changes"])
        assert no_changes.returncode == 0 and "not available with app access" in no_changes.stdout.decode()

        now = datetime.now(timezone.utc)
        edit_grant_apps(paths, agent_id, ["files"], [], grantable, "user:owner", True, now, via="test")
        # The helper still holds the access it joined with; the refusal it would give makes it read the access again.
        added = _wsvisit(state_dir, ["get", "files/index"])
        assert "no app named files" not in added.stderr.decode()
        assert "refreshed what the workspace says about this access" in added.stderr.decode()
        assert "could not reach https://files-fi000000." in added.stderr.decode()
        assert _stored_access(state_dir)["scope"] == ["chat", "files"]
        assert _stored_access(state_dir)["token"] == token

        edit_grant_apps(paths, agent_id, [], ["chat"], grantable, "user:owner", True, now, via="test")
        removed = _wsvisit(state_dir, ["get", "chat/index"])
        assert removed.returncode == _EXIT_USAGE, removed.stderr.decode()
        assert "no app named chat in your access; the apps are: files" in removed.stderr.decode()
        assert _stored_access(state_dir)["scope"] == ["files"]

        last = edit_grant_apps(paths, agent_id, [], ["files"], grantable, "user:owner", True, now, via="test")
        assert last.grant is None
        shut_out = _wsvisit(state_dir, ["get", "files/index"])
        assert shut_out.returncode == _EXIT_REVOKED, shut_out.stderr.decode()
        assert "your access to this workspace was revoked" in shut_out.stderr.decode()


@pytest.mark.timeout(60)
def test_a_cancelled_invite_does_not_join(tmp_path: Path) -> None:
    _require_node()
    repo = make_workspace_repo(tmp_path, _PRIMER, _INVITE)
    paths = _agent_access_paths(tmp_path)
    state_dir = _agent_state_dir(tmp_path)

    with _gateway(tmp_path, repo, paths) as gateway_origin:
        now = datetime.now(timezone.utc)
        minted = mint_invite(paths, "workspace", "user:owner", "", None, now, via="test")
        cancel_invite(paths, minted.invite.invite_id, "user:owner", True, now, via="test")

        refused = _wsvisit(state_dir, ["join", gateway_origin, minted.code, "--name", "too late"])
        assert refused.returncode == 1
        assert "join refused (403): this code is not valid or has expired" in refused.stderr.decode()
        assert not (state_dir / _DOMAIN).exists()
        assert load_agent_grants(paths.grants_path) == []


@pytest.mark.timeout(60)
def test_a_visiting_agent_joins_runs_reads_writes_and_is_shut_out_on_revoke(tmp_path: Path) -> None:
    _require_node()
    repo = make_workspace_repo(tmp_path, _PRIMER, _INVITE)
    (repo / "data").mkdir()
    paths = _agent_access_paths(tmp_path)
    state_dir = _agent_state_dir(tmp_path)

    with _gateway(tmp_path, repo, paths) as gateway_origin:
        minted = mint_invite(paths, "workspace", "user:owner", "", None, datetime.now(timezone.utc), via="test")

        joined = _wsvisit(state_dir, ["join", gateway_origin, minted.code, "--name", "e2e agent"])
        assert joined.returncode == 0, joined.stderr.decode()
        assert "# E2E Lab" in joined.stdout.decode()
        assert "build-app" in joined.stdout.decode()
        assert "joined E2E Lab as e2e agent" in joined.stderr.decode()
        assert "wsvisit: your access now covers the whole workspace\n" in joined.stderr.decode()
        # The helper is the copy this gateway publishes, so it has nothing to say about reinstalling.
        assert "not the one the workspace publishes" not in joined.stderr.decode()
        config = json.loads((state_dir / _DOMAIN / "config.json").read_text())

        ran = _wsvisit(state_dir, ["run", "--", "sh", "-c", "echo hello from $PWD; echo trouble >&2; exit 3"])
        assert ran.returncode == 3, ran.stderr.decode()
        assert ran.stdout.decode() == f"hello from {repo}\n"
        assert ran.stderr.decode() == "trouble\n"
        elsewhere = _wsvisit(state_dir, ["run", "--cwd", "data", "--", "pwd"])
        assert elsewhere.returncode == 0 and elsewhere.stdout.decode() == f"{repo / 'data'}\n"
        out_of_time = _wsvisit(state_dir, ["run", "--timeout", "1", "--", "sleep", "600"])
        assert out_of_time.returncode == 1
        assert out_of_time.stderr.decode() == "wsvisit: the command ran out of time and was stopped\n"
        not_started = _wsvisit(state_dir, ["run", "--", "no-such-command-5d0e"])
        assert not_started.returncode == 1
        assert "the command could not be started" in not_started.stderr.decode()
        assert "no-such-command-5d0e" in not_started.stderr.decode()

        source = tmp_path / "note.txt"
        source.write_bytes(b"a note from outside\n")
        written = _wsvisit(state_dir, ["write", "data/note.txt", "--from", str(source), "--mode", "640"])
        assert written.returncode == 0, written.stderr.decode()
        assert (repo / "data" / "note.txt").read_bytes() == b"a note from outside\n"
        assert stat.S_IMODE((repo / "data" / "note.txt").stat().st_mode) == 0o640
        from_stdin = _wsvisit(state_dir, ["write", "data/piped.bin"], stdin_bytes=b"\x00piped\xff")
        assert from_stdin.returncode == 0, from_stdin.stderr.decode()
        read = _wsvisit(state_dir, ["read", "data/piped.bin"])
        assert read.returncode == 0, read.stderr.decode()
        assert read.stdout == b"\x00piped\xff"
        missing = _wsvisit(state_dir, ["read", "data/absent.txt"])
        assert missing.returncode == _EXIT_USAGE, missing.stderr.decode()
        assert "no such file" in missing.stderr.decode()
        a_directory = _wsvisit(state_dir, ["read", "data"])
        assert a_directory.returncode == _EXIT_USAGE
        assert a_directory.stderr.decode() == (
            "wsvisit: read answered 400: could not read data: it is not a regular file\n"
        )

        me = _wsvisit(state_dir, ["me"])
        assert me.returncode == 0, me.stderr.decode()
        assert json.loads(me.stdout.decode())["name"] == "e2e agent"
        assert config["agent_id"] in me.stdout.decode()

        revoke(paths, config["agent_id"], "user:owner", True, datetime.now(timezone.utc), via="test")
        for arguments in (["run", "--", "echo", "still here?"], ["read", "data/note.txt"]):
            shut_out = _wsvisit(state_dir, arguments)
            assert shut_out.returncode == _EXIT_REVOKED, shut_out.stderr.decode()
            assert "revoked" in shut_out.stderr.decode()
            assert shut_out.stdout == b""
