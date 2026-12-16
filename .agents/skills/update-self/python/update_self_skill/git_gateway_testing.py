"""A latchkey gateway whose GitHub connection has expired, and the global git config that
routes GitHub through it, for the tests of fetching past the gateway.

The stand-in answers every request 401 with a Basic challenge, as the gateway answers a
git fetch it holds no valid GitHub credential for, so git fails the way it does in a
workspace: ``could not read Username for '<gateway>'``.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class _RefusingHandler(BaseHTTPRequestHandler):
    def _refuse(self) -> None:
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="latchkey"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = _refuse
    do_POST = _refuse

    def log_message(self, format: str, *args: object) -> None:
        pass


class RefusingGitGateway(ThreadingHTTPServer):
    """Serves on an ephemeral loopback port; :attr:`url` is its base URL."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _RefusingHandler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


def write_gateway_gitconfig(path: Path, gateway_url: str) -> None:
    """A global git config as GitHub sync leaves it: the gateway's rewrite and headers, as
    ``github_sync.wiring`` writes them, beside entries of the user's own that must survive."""
    path.write_text(
        "[safe]\n"
        "\tdirectory = /home/user/workspace\n"
        "[user]\n"
        "\tname = Test User\n"
        "\temail = test@example.com\n"
        '[url "https://github.com/"]\n'
        "\tinsteadOf = git@github.com:\n"
        f'[url "{gateway_url}/gateway/https://github.com/"]\n'
        "\tinsteadOf = https://github.com/\n"
        f'[http "{gateway_url}/"]\n'
        "\textraHeader = X-Latchkey-Gateway-Password: secret\n"
        "\textraHeader = X-Latchkey-Gateway-Permissions-Override: jwt\n"
        "[core]\n"
        "\thooksPath = /home/user/workspace/system/libs/github_sync/git_hooks\n",
        encoding="utf-8",
    )
