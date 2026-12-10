"""The Style Guide server, serving the built Style Guide, for its browser tests."""

import threading
from collections.abc import Iterator

import pytest
from werkzeug.serving import make_server

from style_guide_app.server import STATIC_DIR
from style_guide_app.server import create_app


@pytest.fixture
def style_guide_origin() -> Iterator[str]:
    """The origin of a Style Guide server over the app's own build."""
    if not (STATIC_DIR / "index.html").is_file():
        pytest.fail("The Style Guide is not built: run `npm run build` at system/ first")
    server = make_server("127.0.0.1", 0, create_app(STATIC_DIR), threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
