"""Stand-ins for supervisord's control socket, for the tests of this package and of the code that asks
supervisord through it."""

import socket
import socketserver
import tempfile
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from xmlrpc.server import SimpleXMLRPCDispatcher, SimpleXMLRPCRequestHandler


class _UnixRequestHandler(SimpleXMLRPCRequestHandler):
    # The stock handler sets a TCP-only socket option, which a Unix socket refuses.
    disable_nagle_algorithm = False


class _UnixXMLRPCServer(socketserver.UnixStreamServer, SimpleXMLRPCDispatcher):
    def __init__(self, path: str) -> None:
        SimpleXMLRPCDispatcher.__init__(self, allow_none=True)
        socketserver.UnixStreamServer.__init__(self, path, _UnixRequestHandler)
        self.logRequests = False


@contextmanager
def fake_supervisord(**methods: Callable[..., Any]) -> Generator[Path, None, None]:
    """A stand-in for supervisord's control socket that answers the given XML-RPC methods, served on a
    thread for the duration of the block; yields the socket's path.

    Each keyword names a method of the ``supervisor`` namespace (``stopProcess=...`` answers
    ``supervisor.stopProcess``). The socket sits in a short directory under ``/tmp``, since a Unix
    socket path cannot be long; a sibling path there (``sock.with_name(...)``) is a socket nobody serves.
    """
    with tempfile.TemporaryDirectory(dir="/tmp") as short_dir:
        sock = Path(short_dir) / "s.sock"
        server = _UnixXMLRPCServer(str(sock))
        for name, method in methods.items():
            server.register_function(method, f"supervisor.{name}")
        serving = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}
        )
        serving.start()
        try:
            yield sock
        finally:
            server.shutdown()
            serving.join(timeout=5)
            server.server_close()


@contextmanager
def refused_supervisord() -> Generator[Path, None, None]:
    """A control socket's path where a socket file exists and nothing listens, as after supervisord died."""
    with tempfile.TemporaryDirectory(dir="/tmp") as short_dir:
        path = Path(short_dir) / "s.sock"
        bound = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        bound.bind(str(path))
        bound.close()
        yield path
