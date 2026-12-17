import http.client
import json
import os
import shutil
import socket
import ssl
import subprocess
import threading
from collections.abc import Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from share_gateway.caddyfile import RegisteredApp
from share_gateway.caddyfile import RegisteredAppsReader
from share_gateway.caddyfile import RegistryReadError
from share_gateway.caddyfile import build_frame_ancestors_policy
from share_gateway.caddyfile import build_grantable_service_names
from share_gateway.caddyfile import build_internal_app_names
from share_gateway.caddyfile import build_label_to_name
from share_gateway.caddyfile import is_started_on_demand
from share_gateway.caddyfile import parse_registered_apps
from share_gateway.caddyfile import render_caddyfile
from share_gateway.caddyfile import render_compression
from share_gateway.caddyfile import render_service_route
from share_gateway.caddyfile import render_web_client_access
from share_gateway.testing import origins_that_look_like
from share_gateway.testing import self_signed_dns_certificate_and_key

_DOMAIN = "host-" + "a" * 32 + "." + "b" * 32 + ".us1.imbueminds.com"
_AUTH_LABEL = "auth-x7k9q2w1"

_APPS_TOML = """
[[apps]]
name = "system_interface"
url = "http://localhost:8000"
label = "system_interface-aaaa1111"

[[apps]]
name = "terminal"
url = "http://localhost:7681"
label = "terminal-bbbb2222"

[[apps]]
name = "my-app"
url = "http://127.0.0.1:5000"
label = "my-app-cccc3333"
"""


_CHROME_ORIGIN = "https://minds.imbue.com"


def _render(apps_toml: str = _APPS_TOML, chrome_origin: str = _CHROME_ORIGIN) -> str:
    return render_caddyfile(
        workspace_domain=_DOMAIN,
        apps=parse_registered_apps(apps_toml),
        auth_label=_AUTH_LABEL,
        tls_cert_path=Path("/secrets/cert.pem"),
        tls_key_path=Path("/secrets/key.pem"),
        https_port=8443,
        gateway_port=8791,
        chrome_origin=chrome_origin,
        access_log_path=Path("/state/share_gateway/access.log"),
    )


def test_caddyfile_consumes_proxy_protocol_from_loopback_before_tls() -> None:
    # frpc stamps each spliced connection with PROXY protocol v2; the wrapper
    # must sit before the tls wrapper (the header precedes the handshake) and
    # only loopback -- frpc -- may assert a client address.
    rendered = _render()

    assert "listener_wrappers" in rendered
    assert "proxy_protocol" in rendered
    assert "allow 127.0.0.1/32" in rendered
    proxy_protocol_idx = rendered.index("proxy_protocol")
    tls_wrapper_idx = rendered.index("tls", proxy_protocol_idx)
    assert proxy_protocol_idx < tls_wrapper_idx


def test_parse_registered_apps_skips_malformed_or_unlabeled_rows() -> None:
    apps = parse_registered_apps(
        """
[[apps]]
name = "good"
url = "http://localhost:5001"
label = "good-12345678"

[[apps]]
name = "no-port"
url = "http://localhost"
label = "no-port-00000000"

[[apps]]
name = "no-label"
url = "http://localhost:5003"

[[apps]]
url = "http://localhost:5002"
label = "orphan-99999999"
"""
    )
    assert [(a.name, a.label, a.backend_host, a.backend_port) for a in apps] == [
        ("good", "good-12345678", "localhost", 5001)
    ]


@pytest.mark.parametrize(
    "apps_toml", ["not toml [[", 'apps = "web"', "apps = 3"], ids=["not-toml", "string", "number"]
)
def test_a_registry_that_is_not_a_list_of_rows_is_unreadable_rather_than_empty(apps_toml: str) -> None:
    with pytest.raises(RegistryReadError):
        parse_registered_apps(apps_toml)


def test_the_registry_reader_keeps_its_last_good_read_while_the_file_is_unreadable(tmp_path: Path) -> None:
    apps_toml_path = tmp_path / "apps.toml"
    reader = RegisteredAppsReader(apps_toml_path)

    before_any_write = reader.read()
    apps_toml_path.write_text(_APPS_TOML)
    first_good = reader.read()
    apps_toml_path.write_text("[[apps]\nname = ")
    while_broken = reader.read()
    apps_toml_path.unlink()
    while_missing = reader.read()
    apps_toml_path.write_text(_APPS_TOML.split('[[apps]]\nname = "my-app"', 1)[0])
    after_repair = reader.read()

    assert before_any_write is None
    assert first_good is not None and [app.name for app in first_good] == ["system_interface", "terminal", "my-app"]
    assert while_broken is not None and [app.name for app in while_broken] == [
        "system_interface",
        "terminal",
        "my-app",
    ]
    assert while_missing is not None and [app.name for app in while_missing] == [
        "system_interface",
        "terminal",
        "my-app",
    ]
    assert after_repair is not None and [app.name for app in after_repair] == ["system_interface", "terminal"]


def test_the_registry_reader_has_nothing_before_a_first_good_read(tmp_path: Path) -> None:
    apps_toml_path = tmp_path / "apps.toml"
    apps_toml_path.write_text("apps = 3")
    reader = RegisteredAppsReader(apps_toml_path)

    assert reader.read() is None
    assert reader.apps() == []


def test_parse_registered_apps_carries_the_description_and_the_api_schema_path() -> None:
    (described, bare) = parse_registered_apps(
        """
[[apps]]
name = "notes"
url = "http://localhost:5001"
label = "notes-11111111"
description = "Keeps the person's notes."
api_schema_path = "/api/schema"

[[apps]]
name = "ttyd"
url = "http://localhost:5002"
label = "ttyd-22222222"
description = 7
"""
    )
    assert (described.description, described.api_schema_path) == ("Keeps the person's notes.", "/api/schema")
    assert (bare.description, bare.api_schema_path) == ("", "")


def test_every_registered_row_but_an_internal_one_is_grantable() -> None:
    apps = parse_registered_apps(
        """
[[apps]]
name = "notes"
url = "http://localhost:5001"
label = "notes-11111111"

[[apps]]
name = "chat"
url = "http://localhost:5002"
label = "chat-22222222"
system = true

[[apps]]
name = "terminal-pty"
url = "http://localhost:5003"
label = "terminal-pty-33333333"
internal = true

[[apps]]
name = "odd"
url = "http://localhost:5004"
label = "odd-44444444"
internal = "no"
"""
    )
    assert build_grantable_service_names(apps) == frozenset({"notes", "chat"})


def test_build_label_to_name_maps_labels_back_to_names() -> None:
    apps = parse_registered_apps(_APPS_TOML)
    assert build_label_to_name(apps) == {
        "system_interface-aaaa1111": "system_interface",
        "terminal-bbbb2222": "terminal",
        "my-app-cccc3333": "my-app",
    }


def test_caddyfile_routes_each_service_by_its_label_host() -> None:
    rendered = _render()

    # Only the wildcard is served; the bare domain is deliberately unrouted.
    assert f"https://*.{_DOMAIN}:8443 {{" in rendered
    assert f"https://{_DOMAIN}:8443" not in rendered
    assert "tls /secrets/cert.pem /secrets/key.pem" in rendered
    # The shell is just another labeled service now (no @shell special case).
    assert "@shell" not in rendered
    assert f"@service_system_interface host system_interface-aaaa1111.{_DOMAIN}" in rendered
    assert "reverse_proxy localhost:8000" in rendered
    assert f"@service_terminal host terminal-bbbb2222.{_DOMAIN}" in rendered
    assert "reverse_proxy localhost:7681" in rendered
    assert f"@service_my_app host my-app-cccc3333.{_DOMAIN}" in rendered
    assert "reverse_proxy 127.0.0.1:5000" in rendered
    # A service's readable name must not be routable on its own.
    assert f"host terminal.{_DOMAIN}" not in rendered


def test_caddyfile_confines_auth_surface_to_the_dedicated_auth_label() -> None:
    rendered = _render()

    assert f"@auth host {_AUTH_LABEL}.{_DOMAIN}" in rendered
    assert "handle /_auth/*" in rendered
    # Referrer-Policy keeps the semi-secret labels from leaking via Referer.
    assert "header Referrer-Policy same-origin" in rendered


def test_caddyfile_appends_frame_ancestors_allowing_own_family_and_chrome() -> None:
    rendered = _render()

    assert (
        f"header Content-Security-Policy \"frame-ancestors 'self' https://*.{_DOMAIN} {_CHROME_ORIGIN}\"" in rendered
    )


def test_caddyfile_frame_ancestors_omits_chrome_when_share_carries_none() -> None:
    rendered = _render(chrome_origin="")

    assert f"header Content-Security-Policy \"frame-ancestors 'self' https://*.{_DOMAIN}\"" in rendered
    assert "minds.imbue.com" not in rendered


def test_caddyfile_routes_health_site_wide_and_unauthenticated() -> None:
    rendered = _render()

    # /_health is reachable at every origin (a plain handle, not under @auth or
    # behind forward_auth) so the chrome can probe any workspace origin it has.
    assert "handle /_health {" in rendered
    health_idx = rendered.index("handle /_health {")
    forward_auth_idx = rendered.index("forward_auth 127.0.0.1:8791")
    assert health_idx < forward_auth_idx


def test_build_frame_ancestors_policy_shapes() -> None:
    assert build_frame_ancestors_policy(_DOMAIN, _CHROME_ORIGIN) == (f"'self' https://*.{_DOMAIN} {_CHROME_ORIGIN}")
    assert build_frame_ancestors_policy(_DOMAIN, "") == f"'self' https://*.{_DOMAIN}"


def test_caddyfile_wires_forward_auth_and_loading_fallback() -> None:
    rendered = _render()

    assert "forward_auth 127.0.0.1:8791" in rendered
    assert "uri /_auth/verify" in rendered
    assert "header_up X-Forwarded-Upgrade {header.Upgrade}" in rendered
    # The auth subrequest must not itself look like a WebSocket upgrade: the
    # gateway's WSGI server 400s WS handshakes, which would deny every WS
    # connection at the auth step.
    assert "header_up -Upgrade" in rendered
    # Inbound copies of the gateway's identity headers are stripped before the
    # request reaches a backend, and only the verified /_auth/verify values are
    # injected -- so a client can never forge ownership or an email.
    assert "request_header -X-Imbue-Identity" in rendered
    assert "X-Share-Owner" not in rendered
    assert "copy_headers X-Share-Filtered-Cookie>Cookie X-Imbue-Identity" in rendered
    assert "rewrite * /_auth/loading" in rendered
    assert "auto_https off" in rendered
    # h1/h2 only: h3 is UDP and cannot traverse the SNI-passthrough relay, so
    # it must not be advertised via Alt-Svc.
    assert "protocols h1 h2" in rendered


def test_caddyfile_sends_a_backend_it_cannot_reach_to_the_not_responding_page() -> None:
    rendered = _render()

    # Every failure status caddy raises (a refused connection's 502, a timeout's 504), not one of them alone.
    error_route = rendered.split("handle_errors 5xx {", 1)[1].split("reverse_proxy", 1)[0]
    assert "rewrite * /_auth/unresponsive" in error_route
    # The route-not-loaded fallback keeps its own path, so the gateway can tell the two apart.
    assert rendered.count("rewrite * /_auth/loading") == 1
    assert "rewrite * /_auth/unresponsive" not in rendered.split("handle_errors 5xx {", 1)[0]


def test_caddyfile_strips_a_client_identity_before_any_route_can_pass_it_on() -> None:
    """The error route and the auth label's routes reach the gateway too, so the strip sits at the site level ahead
    of every route rather than inside the one that runs forward_auth."""
    rendered = _render()

    site = rendered.split(f"https://*.{_DOMAIN}:", 1)[1]
    strip = site.index("request_header -X-Imbue-Identity")
    assert rendered.count("request_header -X-Imbue-Identity") == 1
    assert strip < site.index("handle /_health")
    assert strip < site.index("handle_errors 5xx")
    assert strip < site.index("@auth host")


_ON_DEMAND_APPS_TOML = """
[[apps]]
name = "system_interface"
url = "http://localhost:8000"
label = "system_interface-aaaa1111"
program = "system_interface"
critical = true

[[apps]]
name = "files"
url = "http://127.0.0.1:8300"
label = "files-dddd4444"
program = "files"

[[apps]]
name = "shell-sidecar"
url = "http://127.0.0.1:8001"
label = "shell-sidecar-eeee5555"
program = "system_interface"

[[apps]]
name = "agent-preview"
url = "http://127.0.0.1:3000"
label = "agent-preview-ffff6666"

[[apps]]
name = "remote-tool"
url = "http://10.0.0.7:9000"
label = "remote-tool-gggg7777"
program = "remote-tool"
"""


def test_only_a_stoppable_program_on_a_loopback_address_is_started_on_demand() -> None:
    apps = parse_registered_apps(_ON_DEMAND_APPS_TOML)

    started_on_demand = {app.name: is_started_on_demand(app, apps) for app in apps}

    assert started_on_demand == {
        "system_interface": False,
        "files": True,
        "shell-sidecar": False,
        "agent-preview": False,
        "remote-tool": False,
    }


def test_caddyfile_keeps_trying_a_services_backend_for_a_few_seconds_before_it_answers_the_loading_page() -> None:
    rendered = _render()

    # One for each service: an app that is still binding its port is waited for, where the loading page it would
    # otherwise be answered reloads itself only after three seconds.
    assert rendered.count("lb_try_duration 3s") == len(parse_registered_apps(_APPS_TOML))
    assert rendered.count("lb_try_interval 250ms") == len(parse_registered_apps(_APPS_TOML))


def test_caddy_reads_the_time_a_services_backend_is_tried_for(tmp_path: Path) -> None:
    """The retry's syntax is caddy's to judge. Skipped where no caddy is installed, as the adapt test is."""
    caddy = _caddy_binary()
    if caddy is None:
        pytest.skip("caddy is not installed")
    adapted = _adapted_by_caddy(caddy, _render(), tmp_path)

    (server,) = adapted["apps"]["http"]["servers"].values()
    service_proxies = [
        handler
        for route in server["routes"]
        for handler in _handlers_of(route)
        if handler.get("handler") == "reverse_proxy" and "load_balancing" in handler
    ]
    assert len(service_proxies) == len(parse_registered_apps(_APPS_TOML))
    for proxy in service_proxies:
        assert proxy["load_balancing"]["try_duration"] == 3_000_000_000
        assert proxy["load_balancing"]["try_interval"] == 250_000_000


def test_render_caddyfile_routes_the_agent_surface_and_strips_the_admission_token() -> None:
    rendered = render_caddyfile(
        workspace_domain="alpha.example.com",
        apps=[RegisteredApp("chat", "chat-ch111111", "127.0.0.1", 8010, is_grantable=True)],
        auth_label="auth-x7k9q2w1",
        tls_cert_path=Path("/tmp/cert.pem"),
        tls_key_path=Path("/tmp/key.pem"),
        https_port=8443,
        gateway_port=8791,
        chrome_origin="",
        access_log_path=Path("/tmp/access.log"),
    )
    auth_block = rendered[rendered.index("@auth host auth-x7k9q2w1.alpha.example.com") :]
    assert "handle /_agent/* {" in auth_block.split("handle {")[0]
    service_block = rendered[rendered.index("@service_chat host") :]
    assert "header_up -Authorization" in service_block.split("handle {")[0]


def _hardening_block(indent: str) -> str:
    return "\n".join(
        f"{indent}{line}"
        for line in (
            "header {",
            '    Strict-Transport-Security "max-age=31536000; includeSubDomains"',
            "    X-Content-Type-Options nosniff",
            "    -Server",
            "    defer",
            "}",
        )
    )


def test_caddyfile_hardens_every_response_including_the_error_path() -> None:
    rendered = _render()

    assert _hardening_block("    ") in rendered
    # handle_errors runs a handler chain of its own, so the not-responding
    # page needs the block of its own.
    error_block_start = rendered.index("handle_errors 5xx {")
    error_block_end = rendered.index("rewrite * /_auth/unresponsive", error_block_start)
    assert _hardening_block("        ") in rendered[error_block_start:error_block_end]
    # The appended frame-ancestors policy stays a plain (non-deferred) add: a
    # deferred set would overwrite a service's own CSP instead of composing.
    assert rendered.count("Content-Security-Policy") == 1


def _origin_isolation_block(matcher_name: str, indent: str) -> str:
    return "\n".join(
        f"{indent}{line}"
        for line in (
            f"@{matcher_name} host system_interface-aaaa1111.{_DOMAIN}",
            f"header @{matcher_name} {{",
            '    Origin-Agent-Cluster "?1"',
            "    defer",
            "}",
        )
    )


def test_caddyfile_asks_for_the_shells_origin_to_be_isolated_including_on_the_error_path() -> None:
    rendered = _render()

    assert _origin_isolation_block("isolated_origin", "    ") in rendered
    # handle_errors runs a handler chain of its own, and its not-responding page can be the first document a tab
    # loads on the shell's origin, which is the one a browser decides from.
    error_block_start = rendered.index("handle_errors 5xx {")
    error_block_end = rendered.index("rewrite * /_auth/unresponsive", error_block_start)
    assert _origin_isolation_block("isolated_origin_error", "        ") in rendered[error_block_start:error_block_end]
    # Only the shell's origin asks: the apps stay together.
    assert rendered.count("Origin-Agent-Cluster") == 2


def test_caddyfile_asks_for_no_isolation_while_the_shell_is_unregistered() -> None:
    rendered = _render(apps_toml=_APPS_TOML.replace('name = "system_interface"', 'name = "not-the-shell"'))

    assert "Origin-Agent-Cluster" not in rendered


def test_caddyfile_writes_a_bounded_access_log_without_headers_or_query_strings() -> None:
    rendered = _render()

    log_block = rendered[rendered.index("    log {") : rendered.index("    # Labels are semi-secret")]
    assert "output file /state/share_gateway/access.log {" in log_block
    assert "roll_size 8MiB" in log_block and "roll_keep 4" in log_block and "roll_keep_for 720h" in log_block
    assert "wrap json" in log_block
    assert "request>headers delete" in log_block
    assert "resp_headers delete" in log_block
    assert 'request>uri regexp `\\?.*$` ""' in log_block
    # The log sits inside the site block, so it covers every origin of the share.
    assert rendered.index("https://*.") < rendered.index("    log {")


def test_caddyfile_compresses_every_origin() -> None:
    rendered = _render()

    assert render_compression(indent="    ") in rendered
    # In the site block, ahead of every route, so it covers each app's origin.
    assert rendered.index("https://*.") < rendered.index("    encode @compressible") < rendered.index("handle @auth")


def _caddy_binary() -> str | None:
    configured = os.environ.get("CADDY_BINARY", "")
    if configured and Path(configured).exists():
        return configured
    return shutil.which("caddy")


def _adapted_by_caddy(caddy: str, rendered: str, tmp_path: Path) -> dict:
    """``rendered`` as ``caddy adapt`` reads it: the configuration the gateway's caddy would run."""
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text(rendered)
    adapted = subprocess.run(
        [caddy, "adapt", "--config", str(caddyfile), "--adapter", "caddyfile"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert adapted.returncode == 0, adapted.stderr
    return json.loads(adapted.stdout)


def test_the_rendered_caddyfile_adapts_with_the_access_log_filters_in_place(tmp_path: Path) -> None:
    """The log block's syntax is caddy's to judge: ``caddy adapt`` parses the rendered file exactly as the gateway
    would start it. Skipped where no caddy is installed; the workspace image and CI's both install the pinned one."""
    caddy = _caddy_binary()
    if caddy is None:
        pytest.skip("no caddy binary on PATH or in CADDY_BINARY")

    adapted = _adapted_by_caddy(caddy, _render(), tmp_path)

    logs = adapted["logging"]["logs"]
    (access_log,) = [log for name, log in logs.items() if name != "default"]
    assert access_log["writer"] == {
        "filename": "/state/share_gateway/access.log",
        "output": "file",
        "roll_keep": 4,
        "roll_keep_days": 30,
        "roll_size_mb": 8,
    }
    assert access_log["encoder"]["format"] == "filter" and access_log["encoder"]["wrap"] == {"format": "json"}
    (server,) = adapted["apps"]["http"]["servers"].values()
    encoders = [
        handler for route in server["routes"] for handler in _handlers_of(route) if handler["handler"] == "encode"
    ]
    assert encoders and set(encoders[0]["encodings"]) == {"gzip", "zstd"}
    assert access_log["encoder"]["fields"] == {
        "request>headers": {"filter": "delete"},
        "request>tls": {"filter": "delete"},
        "resp_headers": {"filter": "delete"},
        "request>uri": {"filter": "regexp", "regexp": "\\?.*$"},
    }


def _handlers_of(route: dict) -> list[dict]:
    """Every handler under one adapted route, through the subroutes caddy nests a site block's directives in."""
    found: list[dict] = []
    for handler in route.get("handle", []):
        found.append(handler)
        for nested in handler.get("routes", []):
            found.extend(_handlers_of(nested))
    return found


_APP_SCRIPT = b"function f() { return 'abcdefghij'; }\n" * 2000
# The test app's event stream stays quiet until the test has its headers, then sends its one event.
_STREAM_RELEASED = threading.Event()


class _AppBackend(BaseHTTPRequestHandler):
    """An app behind the share: a script it serves whole, in a range or as its headers alone, and a quiet event
    stream."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_HEAD(self) -> None:
        self._serve(is_head=True)

    def do_GET(self) -> None:
        self._serve(is_head=False)

    def _serve(self, is_head: bool) -> None:
        if self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.flush()
            _STREAM_RELEASED.wait(timeout=10)
            event = b"data: hello\n\n"
            self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(event), event))
            return
        byte_range = self.headers.get("Range")
        if byte_range is None:
            body = _APP_SCRIPT
            self.send_response(200)
        else:
            first, last = (int(bound) for bound in byte_range.removeprefix("bytes=").split("-"))
            body = _APP_SCRIPT[first : last + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {first}-{last}/{len(_APP_SCRIPT)}")
        self.send_header("Content-Type", "text/javascript; charset=utf-8")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not is_head:
            self.wfile.write(body)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _request(
    port: int, method: str, path: str, headers: dict[str, str], timeout_seconds: float = 10
) -> http.client.HTTPResponse:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout_seconds)
    connection.request(method, path, headers=headers)
    return connection.getresponse()


@contextmanager
def _caddy_running(caddy: str, caddyfile_text: str, tmp_path: Path) -> Generator[None, None, None]:
    """Run caddy on ``caddyfile_text`` for as long as the block lasts, entered once caddy is serving it."""
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text(caddyfile_text)
    caddy_env = {**os.environ, "XDG_DATA_HOME": str(tmp_path / "data"), "XDG_CONFIG_HOME": str(tmp_path / "config")}
    # Caddy connects back to this listener once its config is running, so no request races its start.
    ready = socket.create_server(("127.0.0.1", 0))
    ready.settimeout(15)
    with (tmp_path / "caddy.log").open("w") as caddy_log:
        server = subprocess.Popen(
            [
                caddy,
                "run",
                "--config",
                str(caddyfile),
                "--adapter",
                "caddyfile",
                "--pingback",
                f"127.0.0.1:{ready.getsockname()[1]}",
            ],
            stdout=caddy_log,
            stderr=subprocess.STDOUT,
            env=caddy_env,
        )
    try:
        try:
            ready.accept()[0].close()
        except TimeoutError:
            pytest.fail((tmp_path / "caddy.log").read_text())
        yield
    finally:
        ready.close()
        server.terminate()
        server.wait(timeout=10)


def test_caddy_compresses_a_plain_get_but_not_a_head_a_range_or_an_event_stream(tmp_path: Path) -> None:
    """The rendered compression, run by caddy in front of an app: a plain GET is compressed, while a HEAD keeps the
    real length, a ranged request gets a plain 206, and an event stream's headers arrive while it is still quiet,
    before its first event. Skipped where no caddy is installed, as the adapt test is."""
    caddy = _caddy_binary()
    if caddy is None:
        pytest.skip("no caddy binary on PATH or in CADDY_BINARY")
    backend = ThreadingHTTPServer(("127.0.0.1", 0), _AppBackend)
    threading.Thread(target=backend.serve_forever, daemon=True).start()
    port = _free_port()
    caddyfile_text = (
        "{\n    admin off\n    auto_https off\n}\n"
        f"http://127.0.0.1:{port} {{\n{render_compression(indent='    ')}\n"
        f"    reverse_proxy 127.0.0.1:{backend.server_port}\n}}\n"
    )
    _STREAM_RELEASED.clear()
    try:
        with _caddy_running(caddy, caddyfile_text, tmp_path):
            whole = _request(port, "GET", "/app.js", {"Accept-Encoding": "gzip"})
            assert whole.getheader("Content-Encoding") == "gzip"
            assert len(whole.read()) < len(_APP_SCRIPT)

            head = _request(port, "HEAD", "/app.js", {"Accept-Encoding": "gzip"})
            assert head.getheader("Content-Encoding") is None
            assert head.getheader("Content-Length") == str(len(_APP_SCRIPT))

            # Well past the size caddy starts compressing at, so only the matcher keeps the range plain.
            ranged = _request(port, "GET", "/app.js", {"Accept-Encoding": "gzip", "Range": "bytes=0-9999"})
            assert ranged.status == 206
            assert ranged.getheader("Content-Encoding") is None
            assert ranged.read() == _APP_SCRIPT[:10000]

            # The headers arrive while the stream has sent nothing yet: an encoder holding them would time this
            # out, well before the app gives up waiting and sends its event anyway.
            stream = _request(
                port, "GET", "/events", {"Accept-Encoding": "gzip", "Accept": "text/event-stream"}, timeout_seconds=5
            )
            assert stream.getheader("Content-Encoding") is None
            _STREAM_RELEASED.set()
            assert stream.read() == b"data: hello\n\n"
    finally:
        _STREAM_RELEASED.set()
        backend.shutdown()


# What the Datalib app sends (system/apps/datalib/launch_datalib_http.py): any https page may frame it, so the
# gateway's own policy is all that keeps a stranger's page from doing so.
_LOOSE_APP_POLICY = "frame-ancestors http://localhost:* http://127.0.0.1:* https:"


class _LooselyFramedAppAndGateway(BaseHTTPRequestHandler):
    """An app that lets any https page frame it, and the gateway's auth step admitting every request to it."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        is_auth_step = self.path == "/_auth/verify"
        body = b"" if is_auth_step else b"<h1>app</h1>"
        self.send_response(200)
        if not is_auth_step:
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Security-Policy", _LOOSE_APP_POLICY)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _https_get(port: int, host: str, path: str) -> http.client.HTTPResponse:
    """GET ``path`` from the share origin ``host``, served on loopback ``port`` under a certificate nobody signed."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    connection = http.client.HTTPConnection(host, port, timeout=10)
    connection.sock = context.wrap_socket(
        socket.create_connection(("127.0.0.1", port), timeout=10), server_hostname=host
    )
    connection.request("GET", path, headers={"Host": host})
    return connection.getresponse()


@contextmanager
def _share_running(
    caddy: str, apps: list[RegisteredApp], gateway_port: int, tmp_path: Path
) -> Generator[int, None, None]:
    """Run caddy on the whole file rendered for ``apps``, under a certificate nobody signed, for as long as the
    block lasts. Gives the loopback port the share is served on."""
    cert_pem, key_pem = self_signed_dns_certificate_and_key([_DOMAIN, f"*.{_DOMAIN}"], days_valid=1)
    cert_path, key_path = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_path.write_text(cert_pem)
    key_path.write_text(key_pem)
    port = _free_port()
    rendered = render_caddyfile(
        workspace_domain=_DOMAIN,
        apps=apps,
        auth_label=_AUTH_LABEL,
        tls_cert_path=cert_path,
        tls_key_path=key_path,
        https_port=port,
        gateway_port=gateway_port,
        chrome_origin=_CHROME_ORIGIN,
        access_log_path=tmp_path / "access.log",
    )
    # The admin port is one fixed number, which another caddy on this machine may hold.
    assert "admin localhost:2019" in rendered
    with _caddy_running(caddy, rendered.replace("admin localhost:2019", "admin off"), tmp_path):
        yield port


def test_caddy_sends_the_share_s_framing_policy_beside_an_app_s_own(tmp_path: Path) -> None:
    """A browser enforces every policy it is sent, so an app may leave who can frame it to the gateway only as long
    as the gateway's policy arrives next to the app's, neither replacing the other. The whole rendered file, run by
    caddy in front of an app that lets any https page frame it. Skipped where no caddy is installed, as the adapt
    test is."""
    caddy = _caddy_binary()
    if caddy is None:
        pytest.skip("no caddy binary on PATH or in CADDY_BINARY")
    backend = ThreadingHTTPServer(("127.0.0.1", 0), _LooselyFramedAppAndGateway)
    threading.Thread(target=backend.serve_forever, daemon=True).start()
    apps = [RegisteredApp("my-app", "my-app-cccc3333", "127.0.0.1", backend.server_port, is_grantable=True)]
    try:
        with _share_running(caddy, apps, backend.server_port, tmp_path) as port:
            answer = _https_get(port, f"my-app-cccc3333.{_DOMAIN}", "/")
            assert (answer.status, answer.read()) == (200, b"<h1>app</h1>")
            assert sorted(answer.headers.get_all("Content-Security-Policy", [])) == sorted(
                [_LOOSE_APP_POLICY, f"frame-ancestors {build_frame_ancestors_policy(_DOMAIN, _CHROME_ORIGIN)}"]
            )
    finally:
        backend.shutdown()


class _SelfIsolatingShell(BaseHTTPRequestHandler):
    """The shell as it answers: every response asks for its origin's isolation itself. Each answer closes its
    connection (HTTP/1.0), so the port refuses caddy as soon as the server is closed."""

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        body = b"<h1>shell</h1>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Origin-Agent-Cluster", "?1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


# The last answer waits out the three seconds caddy keeps trying a backend that refuses it.
@pytest.mark.timeout(30)
def test_caddy_asks_once_for_the_shell_s_origin_alone_to_be_isolated_and_on_its_loading_page_too(
    tmp_path: Path,
) -> None:
    """The whole rendered file, run by caddy in front of a shell that sends the header itself and an app that does
    not. The shell's answer carries one value, since caddy's beside the shell's would not parse as the header's one
    boolean; the app's carries none; and once the shell is gone, the loading page answered on its origin, which
    can be the first document a tab loads there, carries it too. Skipped where no caddy is installed, as the adapt
    test is."""
    caddy = _caddy_binary()
    if caddy is None:
        pytest.skip("no caddy binary on PATH or in CADDY_BINARY")
    app_and_gateway = ThreadingHTTPServer(("127.0.0.1", 0), _LooselyFramedAppAndGateway)
    shell = ThreadingHTTPServer(("127.0.0.1", 0), _SelfIsolatingShell)
    for server in (app_and_gateway, shell):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    apps = [
        RegisteredApp(
            "system_interface", "system_interface-aaaa1111", "127.0.0.1", shell.server_port, is_grantable=False
        ),
        RegisteredApp("my-app", "my-app-cccc3333", "127.0.0.1", app_and_gateway.server_port, is_grantable=True),
    ]
    shell_host = f"system_interface-aaaa1111.{_DOMAIN}"
    try:
        with _share_running(caddy, apps, app_and_gateway.server_port, tmp_path) as port:
            from_the_shell = _https_get(port, shell_host, "/")
            assert (from_the_shell.status, from_the_shell.read()) == (200, b"<h1>shell</h1>")
            assert from_the_shell.headers.get_all("Origin-Agent-Cluster") == ["?1"]

            from_the_app = _https_get(port, f"my-app-cccc3333.{_DOMAIN}", "/")
            assert (from_the_app.status, from_the_app.read()) == (200, b"<h1>app</h1>")
            assert from_the_app.headers.get_all("Origin-Agent-Cluster") is None

            shell.shutdown()
            shell.server_close()
            loading = _https_get(port, shell_host, "/")
            # The stand-in gateway answers the loading page's path with the one page it has.
            assert loading.read() == b"<h1>app</h1>"
            assert loading.headers.get_all("Origin-Agent-Cluster") == ["?1"]
    finally:
        app_and_gateway.shutdown()
        shell.shutdown()


# The apps of ``_APPS_TOML``, with the shell registered as a workspace registers it: internal.
_APPS_TOML_WITH_AN_INTERNAL_APP = """
[[apps]]
name = "system_interface"
url = "http://localhost:8000"
label = "shell-dddd4444"
internal = true

[[apps]]
name = "terminal"
url = "http://localhost:7681"
label = "terminal-bbbb2222"

[[apps]]
name = "my-app"
url = "http://127.0.0.1:5000"
label = "my-app-cccc3333"
"""
_INTERNAL_HOST = f"shell-dddd4444.{_DOMAIN}"
_GRANTABLE_HOST = f"my-app-cccc3333.{_DOMAIN}"
_AUTH_HOST = f"{_AUTH_LABEL}.{_DOMAIN}"


def test_caddyfile_lets_the_web_client_call_the_workspace_routes_of_internal_apps_alone() -> None:
    rendered = _render(apps_toml=_APPS_TOML_WITH_AN_INTERNAL_APP)

    matcher = rendered.split("@web_client_workspace_routes {", 1)[1].split("}", 1)[0]
    assert f"host {_INTERNAL_HOST}\n" in matcher
    assert "path /api/workspace/*" in matcher
    assert f"header Origin {_CHROME_ORIGIN}" in matcher
    # An app a per-app grant admits a visitor to is never one of the hosts.
    assert _GRANTABLE_HOST not in matcher
    assert f'Access-Control-Allow-Origin "{_CHROME_ORIGIN}"' in rendered
    assert 'Access-Control-Allow-Credentials "true"' in rendered
    # The permission check is answered ahead of the auth label's routes and of the auth step.
    assert rendered.index("handle @web_client_workspace_routes_permission_check") < rendered.index("handle @auth")
    assert rendered.index("handle @web_client_agent_routes_permission_check") < rendered.index("handle @auth")
    assert rendered.index("handle @web_client_workspace_routes_permission_check") < rendered.index(
        "forward_auth 127.0.0.1"
    )


def _web_client_permission_check(host: str, path: str) -> dict:
    """The matcher caddy adapts for the web client's permission check of ``path`` on ``host``."""
    return {"header": {"Origin": [_CHROME_ORIGIN]}, "host": [host], "method": ["OPTIONS"], "path": [path]}


def test_caddy_orders_the_web_clients_permission_checks_and_the_identity_strip_ahead_of_the_auth_step(
    tmp_path: Path,
) -> None:
    """Caddy orders a site block's directives by its own rules, so where the rendered file states one decides
    nothing. In the whole file as caddy adapts it, the permission check of each set of routes the web client
    calls is answered ahead of the auth label's routes and of the step that asks for a session, and an identity
    header that arrives is deleted ahead of that step, which is what keeps a client from setting the web client's
    mark. Skipped where no caddy is installed, as the adapt test is."""
    caddy = _caddy_binary()
    if caddy is None:
        pytest.skip("no caddy binary on PATH or in CADDY_BINARY")

    adapted = _adapted_by_caddy(caddy, _render(apps_toml=_APPS_TOML_WITH_AN_INTERNAL_APP), tmp_path)

    (server,) = adapted["apps"]["http"]["servers"].values()
    (site,) = server["routes"]
    (site_handler,) = site["handle"]
    # The site's handle blocks are one group, of which the first whose matcher fits a request is the only one run.
    handle_routes = [route for route in site_handler["routes"] if "group" in route]
    assert len({route["group"] for route in handle_routes}) == 1
    matchers = [route.get("match") for route in handle_routes]
    workspace_check = [_web_client_permission_check(_INTERNAL_HOST, "/api/workspace/*")]
    agent_check = [_web_client_permission_check(_AUTH_HOST, "/_agent/*")]
    auth_label = [{"host": [_AUTH_HOST]}]
    assert matchers[-1] is None
    assert matchers.index(workspace_check) < matchers.index(auth_label)
    assert matchers.index(agent_check) < matchers.index(auth_label)
    for check in (workspace_check, agent_check):
        answer = _handlers_of(handle_routes[matchers.index(check)])[-1]
        assert answer == {"handler": "static_response", "status_code": 204}

    # The strip is a site-wide route ahead of the whole group, so no route sees a copy a client sent.
    ahead_of_the_group = site_handler["routes"][: site_handler["routes"].index(handle_routes[0])]
    site_wide_handlers = [handler for route in ahead_of_the_group if "match" not in route for handler in route["handle"]]
    assert {"handler": "headers", "request": {"delete": ["X-Imbue-Identity"]}} in site_wide_handlers
    (behind_the_auth_step,) = handle_routes[-1]["handle"]
    (first_handler, *_rest) = behind_the_auth_step["routes"][0]["handle"]
    assert first_handler["handler"] == "reverse_proxy"
    assert first_handler["rewrite"]["uri"] == "/_auth/verify"


def test_caddyfile_lets_the_web_client_call_the_agent_routes_on_the_auth_label() -> None:
    rendered = _render()

    matcher = rendered.split("@web_client_agent_routes {", 1)[1].split("}", 1)[0]
    assert f"host {_AUTH_HOST}\n" in matcher
    assert "path /_agent/*" in matcher
    # With no internal app registered there is no workspace route to call.
    assert "@web_client_workspace_routes" not in rendered


def test_caddyfile_names_no_other_origin_when_the_share_carries_no_web_client() -> None:
    rendered = _render(apps_toml=_APPS_TOML_WITH_AN_INTERNAL_APP, chrome_origin="")

    assert "Access-Control-Allow-Origin" not in rendered
    assert "@web_client" not in rendered


def test_only_an_internal_row_is_an_internal_app() -> None:
    apps = parse_registered_apps(_APPS_TOML_WITH_AN_INTERNAL_APP)

    assert build_internal_app_names(apps) == frozenset({"system_interface"})


class _RecordingBackend(BaseHTTPRequestHandler):
    """An app behind the share that answers every request and records which ones reached it."""

    protocol_version = "HTTP/1.1"
    reached: list[tuple[str, str]] = []

    def log_message(self, format: str, *args: object) -> None:
        return

    def _answer(self) -> None:
        type(self).reached.append((self.command, self.path))
        body = b'{"ok":true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _answer
    do_PUT = _answer
    do_OPTIONS = _answer


def test_caddy_answers_the_web_clients_permission_check_and_lets_it_read_answers(tmp_path: Path) -> None:
    """The rendered web client access, run by caddy in front of an app: the browser's permission check is answered
    by caddy and never reaches the app, an answer to the web client's origin carries the headers that let its page
    read it, and no other origin, path or host gets either. Skipped where no caddy is installed."""
    caddy = _caddy_binary()
    if caddy is None:
        pytest.skip("no caddy binary on PATH or in CADDY_BINARY")
    _RecordingBackend.reached = []
    backend = ThreadingHTTPServer(("127.0.0.1", 0), _RecordingBackend)
    threading.Thread(target=backend.serve_forever, daemon=True).start()
    port = _free_port()
    access = render_web_client_access(
        _DOMAIN, parse_registered_apps(_APPS_TOML_WITH_AN_INTERNAL_APP), _AUTH_LABEL, _CHROME_ORIGIN
    )
    caddyfile_text = (
        "{\n    admin off\n    auto_https off\n}\n"
        f"http://:{port} {{\n{access}\n"
        f"    handle {{\n        reverse_proxy 127.0.0.1:{backend.server_port}\n    }}\n}}\n"
    )

    def ask(method: str, host: str, path: str, origin: str) -> http.client.HTTPResponse:
        response = _request(port, method, path, {"Host": host, "Origin": origin})
        response.read()
        return response

    try:
        with _caddy_running(caddy, caddyfile_text, tmp_path):
            check = ask("OPTIONS", _INTERNAL_HOST, "/api/workspace/update/schedule", _CHROME_ORIGIN)
            assert check.status == 204
            assert check.getheader("Access-Control-Allow-Origin") == _CHROME_ORIGIN
            assert check.getheader("Access-Control-Allow-Credentials") == "true"
            assert check.getheader("Access-Control-Allow-Methods") == "GET, POST, PUT, PATCH, DELETE"
            assert check.getheader("Access-Control-Allow-Headers") == "Content-Type"
            assert _RecordingBackend.reached == []

            call = ask("PUT", _INTERNAL_HOST, "/api/workspace/profile", _CHROME_ORIGIN)
            assert call.status == 200
            assert call.getheader("Access-Control-Allow-Origin") == _CHROME_ORIGIN
            assert call.getheader("Access-Control-Allow-Credentials") == "true"
            assert {value.strip() for value in (call.getheader("Vary") or "").split(",")} == {
                "Accept-Encoding",
                "Origin",
            }

            agent_check = ask("OPTIONS", _AUTH_HOST, "/_agent/grants/agent-1", _CHROME_ORIGIN)
            assert agent_check.status == 204
            agent_call = ask("GET", _AUTH_HOST, "/_agent/grants", _CHROME_ORIGIN)
            assert agent_call.getheader("Access-Control-Allow-Origin") == _CHROME_ORIGIN
            assert _RecordingBackend.reached == [("PUT", "/api/workspace/profile"), ("GET", "/_agent/grants")]

            # Another origin, one that only looks like the web client's, another path, and an app a per-app grant
            # admits to: each reaches the app as it always did, permission check included, and its answer names no
            # origin.
            _RecordingBackend.reached = []
            unanswered = (
                *(
                    (method, _INTERNAL_HOST, "/api/workspace/profile", origin)
                    for origin in ("https://evil.example.com", *origins_that_look_like(_CHROME_ORIGIN))
                    for method in ("OPTIONS", "PUT")
                ),
                ("OPTIONS", _INTERNAL_HOST, "/api/chats", _CHROME_ORIGIN),
                ("PUT", _INTERNAL_HOST, "/api/chats", _CHROME_ORIGIN),
                ("OPTIONS", _GRANTABLE_HOST, "/api/workspace/profile", _CHROME_ORIGIN),
                ("PUT", _GRANTABLE_HOST, "/api/workspace/profile", _CHROME_ORIGIN),
                ("OPTIONS", _INTERNAL_HOST, "/_agent/grants", _CHROME_ORIGIN),
            )
            for method, host, path, origin in unanswered:
                other = ask(method, host, path, origin)
                assert other.status == 200, (method, host, path, origin)
                assert other.getheader("Access-Control-Allow-Origin") is None, (method, host, path, origin)
            assert _RecordingBackend.reached == [(method, path) for method, _host, path, _origin in unanswered]
    finally:
        backend.shutdown()


_WALLPAPER_IMAGE = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8
_WALLPAPER_ETAG = '"1795000000.0-2056-1234567"'


class _ImageBackend(BaseHTTPRequestHandler):
    """The shell behind the share, as far as a route that answers no JSON goes: an image a browser may keep, nothing
    to a browser that holds it already, and nothing where there is no image."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        if self.path == "/api/workspace/none":
            self.send_response(204)
            self.end_headers()
            return
        is_held = self.headers.get("If-None-Match") == _WALLPAPER_ETAG
        self.send_response(304 if is_held else 200)
        self.send_header("ETag", _WALLPAPER_ETAG)
        self.send_header("Cache-Control", "private, no-cache")
        if is_held:
            self.end_headers()
            return
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(_WALLPAPER_IMAGE)))
        self.end_headers()
        self.wfile.write(_WALLPAPER_IMAGE)


def test_caddy_lets_the_web_client_read_a_workspace_routes_answer_that_is_no_json(tmp_path: Path) -> None:
    """The headers that let the web client's page read an answer are added by the request's path and origin, not by
    what the answer is: an image, the 304 a browser that holds it gets, and an answer with no body all carry them,
    and the image arrives as the app sent it, with what a browser needs to keep it. Skipped where no caddy is
    installed."""
    caddy = _caddy_binary()
    if caddy is None:
        pytest.skip("no caddy binary on PATH or in CADDY_BINARY")
    backend = ThreadingHTTPServer(("127.0.0.1", 0), _ImageBackend)
    threading.Thread(target=backend.serve_forever, daemon=True).start()
    port = _free_port()
    access = render_web_client_access(
        _DOMAIN, parse_registered_apps(_APPS_TOML_WITH_AN_INTERNAL_APP), _AUTH_LABEL, _CHROME_ORIGIN
    )
    compression = render_compression(indent="    ")
    caddyfile_text = (
        "{\n    admin off\n    auto_https off\n}\n"
        f"http://:{port} {{\n{compression}\n{access}\n"
        f"    handle {{\n        reverse_proxy 127.0.0.1:{backend.server_port}\n    }}\n}}\n"
    )

    def ask(path: str, headers: dict[str, str]) -> tuple[http.client.HTTPResponse, bytes]:
        response = _request(port, "GET", path, {"Host": _INTERNAL_HOST, "Accept-Encoding": "gzip, zstd", **headers})
        return response, response.read()

    try:
        with _caddy_running(caddy, caddyfile_text, tmp_path):
            image, image_body = ask("/api/workspace/wallpaper", {"Origin": _CHROME_ORIGIN})
            held, held_body = ask(
                "/api/workspace/wallpaper", {"Origin": _CHROME_ORIGIN, "If-None-Match": _WALLPAPER_ETAG}
            )
            none, none_body = ask("/api/workspace/none", {"Origin": _CHROME_ORIGIN})
            elsewhere, _elsewhere_body = ask("/api/workspace/wallpaper", {"Origin": "https://evil.example.com"})
    finally:
        backend.shutdown()

    assert (image.status, image_body) == (200, _WALLPAPER_IMAGE)
    assert image.getheader("Content-Type") == "image/png"
    assert image.getheader("Content-Encoding") is None
    assert (held.status, held_body) == (304, b"")
    assert (none.status, none_body) == (204, b"")
    for answer in (image, held, none):
        assert answer.getheader("Access-Control-Allow-Origin") == _CHROME_ORIGIN, answer.status
        assert answer.getheader("Access-Control-Allow-Credentials") == "true", answer.status
        assert "Origin" in {value.strip() for value in (answer.getheader("Vary") or "").split(",")}, answer.status
    for answer in (image, held):
        assert answer.getheader("ETag") == _WALLPAPER_ETAG
        assert answer.getheader("Cache-Control") == "private, no-cache"
    # A page of any other origin is given nothing to read the image with.
    assert elsewhere.status == 200
    assert elsewhere.getheader("Access-Control-Allow-Origin") is None


# The machine origin

# A shared workspace as its boot registers it: the shell, an app, and the machine origin.
_APPS_TOML_WITH_A_MACHINE_ORIGIN = (
    _APPS_TOML_WITH_AN_INTERNAL_APP
    + """
[[apps]]
name = "machine"
url = "http://host.docker.internal:1990"
label = "machine-eeee5555"
internal = true
"""
)
_MACHINE_HOST = f"machine-eeee5555.{_DOMAIN}"
_MACHINE_ALLOWED_HEADERS = (
    "Content-Type, Content-Digest, Signature, Signature-Input, X-Exec-Audience, X-Exec-Public-Key"
)
_MACHINE_EXPOSED_HEADERS = "Content-Digest, Signature, Signature-Input"
# The content types of every body the doorway's signed listener sends and takes (``libs/doorway/src/signed/types.ts``
# in the mngr repo).
_DOORWAY_CONTENT_TYPES = (
    "application/vnd.imbue.doorway-key",
    "application/vnd.imbue.doorway-envelope",
    "application/vnd.imbue.doorway-refusal",
)


def test_caddyfile_answers_the_permission_check_for_every_path_of_the_machine_origin() -> None:
    rendered = _render(apps_toml=_APPS_TOML_WITH_A_MACHINE_ORIGIN)

    matcher = rendered.split("@web_client_machine_origin {", 1)[1].split("}", 1)[0]
    assert f"host {_MACHINE_HOST}\n" in matcher
    assert "path /*\n" in matcher
    assert f"header Origin {_CHROME_ORIGIN}" in matcher
    answered_headers = rendered.split("header @web_client_machine_origin {", 1)[1].split("}", 1)[0]
    assert f'Access-Control-Allow-Origin "{_CHROME_ORIGIN}"' in answered_headers
    assert 'Access-Control-Allow-Credentials "true"' in answered_headers
    assert f'Access-Control-Expose-Headers "{_MACHINE_EXPOSED_HEADERS}"' in answered_headers
    permission_check = rendered.split("handle @web_client_machine_origin_permission_check {", 1)[1].split("}", 1)[0]
    assert 'Access-Control-Allow-Methods "GET, POST"' in permission_check
    assert f'Access-Control-Allow-Headers "{_MACHINE_ALLOWED_HEADERS}"' in permission_check
    assert 'Access-Control-Max-Age "600"' in permission_check
    assert "respond 204" in permission_check
    assert rendered.index("handle @web_client_machine_origin_permission_check") < rendered.index("handle @auth")
    # No other answer of the share names headers for a page of another origin to read.
    assert rendered.count("Access-Control-Expose-Headers") == 1


def test_the_workspace_routes_block_does_not_cover_the_machine_origin() -> None:
    apps = parse_registered_apps(_APPS_TOML_WITH_A_MACHINE_ORIGIN)
    rendered = _render(apps_toml=_APPS_TOML_WITH_A_MACHINE_ORIGIN)

    for matcher_name in ("@web_client_workspace_routes {", "@web_client_workspace_routes_permission_check {"):
        matcher = rendered.split(matcher_name, 1)[1].split("}", 1)[0]
        assert f"host {_INTERNAL_HOST}\n" in matcher
        assert _MACHINE_HOST not in matcher
    # The row is internal, so no per-app grant admits to it, and it is still no app that serves workspace routes.
    assert "machine" not in build_grantable_service_names(apps)
    assert build_internal_app_names(apps) == frozenset({"system_interface"})


def test_caddyfile_proxies_the_machine_origin_to_the_signed_listener_under_the_path_it_was_asked() -> None:
    (machine,) = [app for app in parse_registered_apps(_APPS_TOML_WITH_A_MACHINE_ORIGIN) if app.name == "machine"]

    route = render_service_route(machine, _DOMAIN)

    assert route in _render(apps_toml=_APPS_TOML_WITH_A_MACHINE_ORIGIN)
    # Nothing rewrites the path or sets a header: the one header taken off is the auth step's own, and a listener
    # that refuses the connection is tried again before any of the request is sent.
    directives = [line.strip() for line in route.splitlines() if line.strip() and not line.strip().startswith("#")]
    assert directives == [
        f"@service_machine host {_MACHINE_HOST}",
        "handle @service_machine {",
        "reverse_proxy host.docker.internal:1990 {",
        "header_up -Authorization",
        "lb_try_duration 3s",
        "lb_try_interval 250ms",
        "}",
        "}",
    ]


def test_caddyfile_names_no_machine_origin_without_a_web_client_or_without_the_row() -> None:
    without_a_web_client = _render(apps_toml=_APPS_TOML_WITH_A_MACHINE_ORIGIN, chrome_origin="")
    without_the_row = _render(apps_toml=_APPS_TOML_WITH_AN_INTERNAL_APP)

    for rendered in (without_a_web_client, without_the_row):
        assert "@web_client_machine_origin" not in rendered
        assert "Access-Control-Expose-Headers" not in rendered
    # The origin itself is still routed for a share with no web client: the row decides that.
    assert f"@service_machine host {_MACHINE_HOST}" in without_a_web_client


def test_no_content_type_of_the_doorway_is_one_caddy_compresses() -> None:
    """A signed body's digest is over the bytes the doorway sent, so the browser has to receive those bytes. Caddy
    matches an answer's content type by prefix, so none of the doorway's may begin with a type it compresses."""
    matched_prefixes = [
        line.split("header Content-Type ", 1)[1].removesuffix("*")
        for line in render_compression(indent="").splitlines()
        if "header Content-Type " in line
    ]

    assert "application/json" in matched_prefixes
    for content_type in _DOORWAY_CONTENT_TYPES:
        assert [prefix for prefix in matched_prefixes if content_type.startswith(prefix)] == [], content_type


def test_caddy_orders_the_machine_origins_permission_check_ahead_of_the_auth_step(tmp_path: Path) -> None:
    """In the whole file as caddy adapts it, the permission check of the machine origin is answered ahead of the
    auth label's routes and of the step that asks for a session, for every path of the origin. Skipped where no
    caddy is installed, as the adapt test is."""
    caddy = _caddy_binary()
    if caddy is None:
        pytest.skip("no caddy binary on PATH or in CADDY_BINARY")

    adapted = _adapted_by_caddy(caddy, _render(apps_toml=_APPS_TOML_WITH_A_MACHINE_ORIGIN), tmp_path)

    (server,) = adapted["apps"]["http"]["servers"].values()
    (site,) = server["routes"]
    (site_handler,) = site["handle"]
    handle_routes = [route for route in site_handler["routes"] if "group" in route]
    matchers = [route.get("match") for route in handle_routes]
    machine_check = [_web_client_permission_check(_MACHINE_HOST, "/*")]
    assert matchers.index(machine_check) < matchers.index([{"host": [_AUTH_HOST]}])
    assert matchers[-1] is None
    assert _handlers_of(handle_routes[matchers.index(machine_check)])[-1] == {
        "handler": "static_response",
        "status_code": 204,
    }
    # The workspace routes' check names the shell alone.
    assert [_web_client_permission_check(_INTERNAL_HOST, "/api/workspace/*")] in matchers


# A body a compressor would shrink: what an envelope's base64 would do far less well.
_SIGNED_ANSWER_BODY = (
    b'{"nonce":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=","ciphertext":"' + b"QUJD" * 4000 + b'"}'
)
_SIGNED_ANSWER_HEADERS = {
    "Content-Digest": "sha-256=:X48E9qOokqqrvdts8nOJRJN3OWDUoyWxBf7kbu9DBPE=:",
    "Signature": "sig1=:dGhlIGRvb3J3YXkgc2lnbmVkIHRoaXMgYW5zd2Vy:",
    "Signature-Input": 'sig1=("@status" "content-digest" "content-type");created=1795000000;keyid="SHA256:abc"',
}
_SIGNED_REQUEST_HEADERS = {
    "Content-Type": "application/vnd.imbue.doorway-envelope",
    "Content-Digest": "sha-256=:RK/0qy18MlBSVnWgjwz6lZEWjP/lF5HF9bvEF8FabDg=:",
    "Signature": "sig1=:dGhlIHRhYiBzaWduZWQgdGhpcyByZXF1ZXN0:",
    "Signature-Input": (
        'sig1=("@method" "@path" "content-digest" "content-type" "x-exec-audience");created=1795000000;nonce="n1"'
    ),
    "X-Exec-Audience": "vm:host-" + "a" * 32,
    "X-Exec-Public-Key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ4Yc1n0Tq3o0a0X2m4oT9rY8yq1L0dG3fWmH1cQe2aB",
}


class _SignedListenerBackend(BaseHTTPRequestHandler):
    """The doorway's signed listener, as far as what reaches it and what it answers goes: it records every request
    whole, and answers a body under the content type the path names, with the three headers that sign it."""

    protocol_version = "HTTP/1.1"
    reached: list[tuple[str, str, dict[str, str], bytes]] = []

    def log_message(self, format: str, *args: object) -> None:
        return

    def _answer(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        type(self).reached.append((self.command, self.path, dict(self.headers.items()), body))
        # ``/as/<subtype>`` answers under ``application/<subtype>``, and every other path as the listener does.
        content_type = (
            f"application/{self.path.removeprefix('/as/')}"
            if self.path.startswith("/as/")
            else "application/vnd.imbue.doorway-envelope"
        )
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        for name, value in _SIGNED_ANSWER_HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(_SIGNED_ANSWER_BODY)))
        self.end_headers()
        self.wfile.write(_SIGNED_ANSWER_BODY)

    do_GET = _answer
    do_POST = _answer
    do_OPTIONS = _answer


def test_caddy_carries_a_signed_request_to_the_machine_origin_and_its_signed_answer_back_untouched(
    tmp_path: Path,
) -> None:
    """The rendered compression, web client access and route of the machine origin, run by caddy in front of a
    stand-in for the signed listener. The browser's permission check is answered by caddy for any path of the
    origin, with the headers a signed request carries. A signed request reaches the listener under the path it was
    sent to, with the headers its signature covers as they were sent and without the one the auth step owns. Its
    answer comes back with the bytes and the three headers the listener sent, never compressed, and names those
    headers for the page to read. Skipped where no caddy is installed."""
    caddy = _caddy_binary()
    if caddy is None:
        pytest.skip("no caddy binary on PATH or in CADDY_BINARY")
    _SignedListenerBackend.reached = []
    backend = ThreadingHTTPServer(("127.0.0.1", 0), _SignedListenerBackend)
    threading.Thread(target=backend.serve_forever, daemon=True).start()
    port = _free_port()
    registered = parse_registered_apps(_APPS_TOML_WITH_A_MACHINE_ORIGIN)
    behind_caddy = [
        RegisteredApp(app.name, app.label, "127.0.0.1", backend.server_port, app.is_grantable) for app in registered
    ]
    access = render_web_client_access(_DOMAIN, registered, _AUTH_LABEL, _CHROME_ORIGIN)
    routes = "".join(render_service_route(app, _DOMAIN) for app in behind_caddy)
    caddyfile_text = (
        "{\n    admin off\n    auto_https off\n}\n"
        f"http://:{port} {{\n{render_compression(indent='    ')}\n{access}\n{routes}}}\n"
    )

    def ask(
        method: str, host: str, path: str, headers: dict[str, str], body: bytes | None = None
    ) -> tuple[http.client.HTTPResponse, bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        connection.request(method, path, body=body, headers={"Host": host, **headers})
        response = connection.getresponse()
        return response, response.read()

    from_the_web_client = {"Origin": _CHROME_ORIGIN, "Accept-Encoding": "gzip, zstd"}
    try:
        with _caddy_running(caddy, caddyfile_text, tmp_path):
            checks = [
                ask("OPTIONS", _MACHINE_HOST, path, {"Origin": _CHROME_ORIGIN})[0]
                for path in ("/doorway/v1/signed", "/doorway/v1/signed/key", "/", "/api/workspace/status")
            ]
            assert _SignedListenerBackend.reached == []

            sent_body = b'{"key_id":"0011223344556677","enc":"AAAA","ciphertext":"BBBB"}'
            envelope, envelope_body = ask(
                "POST",
                _MACHINE_HOST,
                "/doorway/v1/signed",
                {**from_the_web_client, **_SIGNED_REQUEST_HEADERS, "Authorization": "Bearer admission-token"},
                sent_body,
            )
            key, key_body = ask("GET", _MACHINE_HOST, "/doorway/v1/signed/key", from_the_web_client)
            reached = list(_SignedListenerBackend.reached)

            # The same bytes under a type caddy does compress, which is what the listener's own types are spared.
            as_json, as_json_body = ask("GET", _MACHINE_HOST, "/as/json", from_the_web_client)
            spared = [
                ask("GET", _MACHINE_HOST, f"/as/{content_type.removeprefix('application/')}", from_the_web_client)
                for content_type in _DOORWAY_CONTENT_TYPES
            ]

            elsewhere, _elsewhere_body = ask(
                "POST", _MACHINE_HOST, "/doorway/v1/signed", {"Origin": "https://evil.example.com"}, sent_body
            )
            _SignedListenerBackend.reached = []
            # The shell's workspace routes keep their own answer, and the shell answers no check for another path.
            shell_check, _ = ask("OPTIONS", _INTERNAL_HOST, "/api/workspace/status", {"Origin": _CHROME_ORIGIN})
            shell_other, _ = ask("OPTIONS", _INTERNAL_HOST, "/doorway/v1/signed", {"Origin": _CHROME_ORIGIN})
            reached_through_the_shell = [(method, path) for method, path, _, _ in _SignedListenerBackend.reached]
    finally:
        backend.shutdown()

    for check in checks:
        assert check.status == 204
        assert check.getheader("Access-Control-Allow-Origin") == _CHROME_ORIGIN
        assert check.getheader("Access-Control-Allow-Credentials") == "true"
        assert check.getheader("Access-Control-Allow-Methods") == "GET, POST"
        assert check.getheader("Access-Control-Allow-Headers") == _MACHINE_ALLOWED_HEADERS
        assert check.getheader("Access-Control-Expose-Headers") == _MACHINE_EXPOSED_HEADERS
        assert check.getheader("Access-Control-Max-Age") == "600"

    (posted, fetched) = reached
    assert (posted[0], posted[1], posted[3]) == ("POST", "/doorway/v1/signed", sent_body)
    assert (fetched[0], fetched[1]) == ("GET", "/doorway/v1/signed/key")
    arrived = {name.lower(): value for name, value in posted[2].items()}
    for name, value in _SIGNED_REQUEST_HEADERS.items():
        assert arrived[name.lower()] == value, name
    assert "authorization" not in arrived

    for answer, body in ((envelope, envelope_body), (key, key_body), *spared):
        assert answer.status == 200
        assert answer.getheader("Content-Encoding") is None
        assert body == _SIGNED_ANSWER_BODY
        for name, value in _SIGNED_ANSWER_HEADERS.items():
            assert answer.getheader(name) == value, name
        assert answer.getheader("Access-Control-Allow-Origin") == _CHROME_ORIGIN
        assert answer.getheader("Access-Control-Allow-Credentials") == "true"
        assert answer.getheader("Access-Control-Expose-Headers") == _MACHINE_EXPOSED_HEADERS
        assert "Origin" in {value.strip() for value in (answer.getheader("Vary") or "").split(",")}
    assert [answer.getheader("Content-Type") for answer, _ in spared] == list(_DOORWAY_CONTENT_TYPES)
    assert as_json.getheader("Content-Encoding") in ("gzip", "zstd")
    assert len(as_json_body) < len(_SIGNED_ANSWER_BODY)

    # A page of any other origin is given nothing to read an answer with.
    assert elsewhere.status == 200
    assert elsewhere.getheader("Access-Control-Allow-Origin") is None
    assert elsewhere.getheader("Access-Control-Expose-Headers") is None

    assert shell_check.status == 204
    assert shell_check.getheader("Access-Control-Allow-Methods") == "GET, POST, PUT, PATCH, DELETE"
    assert shell_check.getheader("Access-Control-Allow-Headers") == "Content-Type"
    assert shell_check.getheader("Access-Control-Expose-Headers") is None
    assert shell_other.getheader("Access-Control-Allow-Origin") is None
    assert reached_through_the_shell == [("OPTIONS", "/doorway/v1/signed")]
