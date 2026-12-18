"""The Style Guide server, serving the built Style Guide, for its browser tests."""

import threading
from collections.abc import Iterator

import pytest
from werkzeug.serving import make_server

from app_manifest.testing import serving_built_shell_modules
from imbue.app_sdk.shell_client import SHELL_URL_ENVIRONMENT_VARIABLE
from style_guide_app.server import STATIC_DIR
from style_guide_app.server import create_app


@pytest.fixture
def style_guide_origin(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """The origin of a Style Guide server over the app's own build, getting the page kit from a stand-in shell over
    this checkout's build of it."""
    if not (STATIC_DIR / "index.html").is_file():
        pytest.fail("The Style Guide is not built: run `npm run build` at system/ first")
    with serving_built_shell_modules() as shell_url:
        monkeypatch.setenv(SHELL_URL_ENVIRONMENT_VARIABLE, shell_url)
        server = make_server("127.0.0.1", 0, create_app(STATIC_DIR), threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.port}"
        finally:
            server.shutdown()
            thread.join(timeout=5)
