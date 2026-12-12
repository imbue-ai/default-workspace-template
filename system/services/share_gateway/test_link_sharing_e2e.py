"""Link sharing end to end: the ``link-sharing`` CLI opens one app, a stranger signs in through a served gateway.

The gateway app is served on loopback (no caddy, no relay) and reads the workspace's own files the way the runner
wires it: the grants file and the app registry from a temporary workspace checkout, re-read on every request. A fake
broker serves its JWKS on loopback and mints the handoff token a real broker would after a stranger signed in to (or
created) an Imbue account. The CLI runs as its own process from the workspace root, exactly as an agent runs it.

What it proves: a fresh, reviewed app opened with ``link-sharing enable`` admits a signed-out stranger after sign-in;
a sibling link-shareable app not opened refuses them; a critical app with a hand-planted wildcard refuses them; the
admission is recorded as a timed event the monitor reports; ``link-sharing disable`` shuts out the stranger's
existing session on its very next request.
"""

import json
import os
import subprocess
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from urllib.parse import parse_qs
from urllib.parse import urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import algorithms as jwt_algorithms
from werkzeug.serving import make_server

from share_gateway import materials as materials_module
from share_gateway.caddyfile import APPS_TOML_PATH
from share_gateway.caddyfile import read_registered_apps
from share_gateway.handoff import JwksCache
from share_gateway.handoff import SingleUseJtiRegistry
from share_gateway.link_safety import DEFAULT_REVIEWS_DIR
from share_gateway.link_safety import ReviewRecord
from share_gateway.link_safety import save_review
from share_gateway.link_safety import scan
from share_gateway.materials import ShareMaterials
from share_gateway.server import PendingLoginRegistry
from share_gateway.server import build_gateway_app
from share_gateway.session_cookie import SESSION_COOKIE_NAME
from share_gateway.testing import serve_json

_DOMAIN = "alpha.7f3a.us1.example.test"
_AUTH_LABEL = "auth-e2el1nk0"
_KID = "e2e-broker-kid"
_BROKER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_STRANGER_ID = "user-stranger-0001"
_STRANGER_EMAIL = "stranger@example.net"

_APPS_TOML = """
[[apps]]
name = "system_interface"
url = "http://localhost:18000"
label = "system_interface-sh000000"
internal = true
critical = true

[[apps]]
name = "notes"
url = "http://localhost:18001"
label = "notes-no000000"
display_name = "Notes"
program = "notes"

[[apps]]
name = "todo"
url = "http://localhost:18002"
label = "todo-to000000"
program = "todo"

[[apps]]
name = "terminal"
url = "http://localhost:18003"
label = "terminal-te000000"
system = true
critical = true
"""

# Named people only, plus a wildcard someone planted by hand on the terminal, which must open nothing.
_GRANTS = """[workspace]
users = []
emails = ["friend@example.com"]
email_domains = []

[services.terminal]
email_domains = ["*"]
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _make_workspace(root: Path) -> Path:
    repo = root / "workspace"
    _write(repo / str(APPS_TOML_PATH), _APPS_TOML)
    _write(repo / str(materials_module.GRANTS_FILE), _GRANTS)
    for name, port in (("notes", 18001), ("todo", 18002)):
        _write(
            repo / f"system/supervisord.conf.d/{name}.conf",
            f'[program:{name}]\ncommand=bash -c "python3 system/scripts/forward_port.py --manifest '
            f'system/apps/{name}/app.toml --url http://localhost:{port} && exec system/apps/{name}/.venv/bin/{name}"\n',
        )
        _write(repo / f"system/apps/{name}/app.toml", f'name = "{name}"\n')
        _write(repo / f"system/apps/{name}/src/{name}/runner.py", "from flask import Flask\n\napp = Flask(__name__)\n")
    return repo


def _prepare_fresh_review(app: str) -> None:
    """The review the share-app-by-link skill writes: current fingerprint, judged low risk, not yet confirmed."""
    result = scan(app)
    save_review(
        ReviewRecord(
            app=app,
            reviewed_at=datetime.now(timezone.utc),
            code_fingerprint=result.code_fingerprint,
            signals=result.to_json(),
            risk="low",
            personal_data=[],
            findings=[],
            safer_options=[],
            reviewer="e2e-reviewer",
        ),
        DEFAULT_REVIEWS_DIR,
    )


@contextmanager
def _gateway(services_events_dir: Path) -> Generator[str, None, None]:
    jwk = json.loads(jwt_algorithms.RSAAlgorithm.to_jwk(_BROKER_KEY.public_key()))
    with serve_json({"keys": [{**jwk, "kid": _KID, "use": "sig", "alg": "RS256"}]}) as jwks_url:
        app = build_gateway_app(
            materials=ShareMaterials(
                workspace_domain=_DOMAIN,
                relay_token="tok",
                connector_url=f"https://connector.{_DOMAIN}",
                broker_url=f"https://accounts.{_DOMAIN}",
                chrome_origin="",
                is_chrome_origin_refused=False,
            ),
            grants_path=materials_module.GRANTS_FILE,
            signing_secret="e2e-signing-secret-long-enough-for-hs256-use",
            jwks_cache=JwksCache(jwks_url),
            jti_registry=SingleUseJtiRegistry(),
            pending_logins=PendingLoginRegistry(),
            auth_label=_AUTH_LABEL,
            get_registered_apps=lambda: read_registered_apps(APPS_TOML_PATH),
            get_connect_info=lambda: {"ice_servers": [], "candidates": []},
            link_events_dir=services_events_dir,
        )
        server = make_server("127.0.0.1", 0, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, name="e2e-link-gateway", daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join(timeout=10)


def _link_sharing(repo: Path, environ: dict[str, str], *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "share_gateway.link_cli", *arguments],
        cwd=repo,
        env=environ,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _verify(gateway: str, label: str, session: str | None = None) -> httpx.Response:
    headers = {
        "X-Forwarded-Host": f"{label}.{_DOMAIN}",
        "X-Forwarded-Method": "GET",
        "X-Forwarded-Uri": "/",
        "Accept": "text/html,application/xhtml+xml",
    }
    if session is not None:
        headers["Cookie"] = f"{SESSION_COOKIE_NAME}={session}"
    return httpx.get(f"{gateway}/_auth/verify", headers=headers, follow_redirects=False, timeout=30.0)


def _sign_in_as_stranger(gateway: str, label: str, jti: str) -> httpx.Response:
    """A signed-out stranger opens the app's link and signs in at the (fake) broker; answers the gateway's callback."""
    redirect = _verify(gateway, label)
    assert redirect.status_code == 302, redirect.text
    query = parse_qs(urlsplit(redirect.headers["Location"]).query)
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "sub": _STRANGER_ID,
            "email": _STRANGER_EMAIL,
            "owner": False,
            "aud": _DOMAIN,
            "jti": jti,
            "nonce": query["state"][0],
            "iat": now,
            "exp": now + timedelta(seconds=60),
        },
        _BROKER_KEY,
        algorithm="RS256",
        headers={"kid": _KID},
    )
    return httpx.get(
        f"{gateway}/_auth/callback",
        params={"token": token, "state": query["state"][0]},
        follow_redirects=False,
        timeout=30.0,
    )


def _session_from(callback: httpx.Response) -> str:
    """The session cookie's value (set for the workspace domain, so no loopback cookie jar keeps it)."""
    prefix = f"{SESSION_COOKIE_NAME}="
    [header] = [value for value in callback.headers.get_list("set-cookie") if value.startswith(prefix)]
    return header[len(prefix) :].split(";", 1)[0]


def test_a_link_opened_by_the_cli_admits_a_stranger_to_that_app_only_until_it_is_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_workspace(tmp_path)
    monkeypatch.chdir(repo)
    services_events_dir = tmp_path / "agents" / "agent-services" / "events" / "link_sharing"
    environ = {
        **os.environ,
        "MNGR_AGENT_STATE_DIR": str(tmp_path / "agents" / "agent-chat"),
        "MNGR_AGENT_ID": "agent-chat",
        "MNGR_HOST_DIR": str(tmp_path),
    }
    for name in ("ROUTINES_RUN_DIR", "ROUTINES_ROUTINE_ID"):
        environ.pop(name, None)

    with _gateway(services_events_dir) as gateway:
        # Before the link is opened, the stranger signs in and is refused at the callback.
        assert _sign_in_as_stranger(gateway, "notes-no000000", "jti-before").status_code == 403

        # The CLI refuses to open the app without a review, and opens it once a fresh one exists.
        unreviewed = _link_sharing(repo, environ, "enable", "notes", "--confirm")
        assert unreviewed.returncode == 2 and "share-app-by-link" in unreviewed.stderr
        _prepare_fresh_review("notes")
        opened = _link_sharing(repo, environ, "enable", "notes", "--confirm", "--by", "user:owner")
        assert opened.returncode == 0, opened.stderr
        assert "WARNING: anyone who has the link to Notes will be able to get in." in opened.stdout
        assert "Notes is now open to anyone with its link" in opened.stdout

        callback = _sign_in_as_stranger(gateway, "notes-no000000", "jti-after")
        assert callback.status_code == 302, callback.text
        assert callback.headers["Location"] == "https://notes-no000000.alpha.7f3a.us1.example.test/"
        session = _session_from(callback)
        assert _verify(gateway, "notes-no000000", session).status_code == 200
        # A sibling app that can be shared by link but was not opened.
        assert _verify(gateway, "todo-to000000", session).status_code == 403
        # A critical app with a wildcard planted by hand, and the shell.
        assert _verify(gateway, "terminal-te000000", session).status_code == 403
        assert _verify(gateway, "system_interface-sh000000", session).status_code == 403

        # The admission is a timed event the monitor reads back from the gateway's (another agent's) state dir.
        monitored = _link_sharing(repo, environ, "monitor", "--json")
        assert monitored.returncode == 0, monitored.stderr
        report = json.loads(monitored.stdout)
        assert report["link_open_apps"] == ["notes"]
        # The owner's yes was recorded by enable, so the stranger's visit is the only thing to report.
        assert [(finding["kind"], finding["message"]) for finding in report["findings"]] == [
            ("new_visitors", f"1 new person came into notes through its link: {_STRANGER_EMAIL}.")
        ]

        # Closing the link shuts out the existing session on its next request.
        closed = _link_sharing(repo, environ, "disable", "notes", "--by", "user:owner")
        assert closed.returncode == 0, closed.stderr
        assert _verify(gateway, "notes-no000000", session).status_code == 403

    listed = _link_sharing(repo, environ, "list", "--json")
    assert listed.returncode == 0, listed.stderr
    notes = next(entry for entry in json.loads(listed.stdout)["apps"] if entry["app"] == "notes")
    assert (notes["is_link_open"], notes["review_status"], notes["is_owner_confirmed"]) == (False, "fresh", True)
    changes = (tmp_path / "agents" / "agent-chat" / "events" / "link_sharing" / "events.jsonl").read_text()
    assert [json.loads(line)["type"] for line in changes.splitlines()] == ["link_enabled", "link_disabled"]
