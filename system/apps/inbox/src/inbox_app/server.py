"""The inbox app: the workspace's notifications, kept as its data, with the routes senders inside the workspace post
to and the owner's clients read and clear them through.

Services run from /home/user/workspace (the repo root). The app keeps everything under ``INBOX_DATA_DIR``
(``data/.apps/inbox`` by default).

- Listen address: bind ``HOST`` and ``PORT``, which default to the loopback address and this app's assigned port
  but honor ``INBOX_APP_HOST`` and ``INBOX_APP_PORT``, so a preview can boot on a spare port beside the live one.

This is a synchronous Flask app served by the threaded Werkzeug server, on an origin of its own.
"""

import os
from pathlib import Path
from typing import Final

from flask import Flask
from flask.typing import ResponseReturnValue
from loguru import logger
from werkzeug.serving import run_simple

from imbue.app_sdk.api_schema import DEFAULT_API_SCHEMA_PATH
from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.api_schema import register_api_schema_route
from imbue.app_sdk.request_guard import install_request_guard
from imbue.app_sdk.routes import model_response
from imbue.imbue_common.logging import setup_logging
from inbox_app.data_types import HealthResponse

HOST: Final[str] = os.environ.get("INBOX_APP_HOST", "127.0.0.1")
PORT: Final[int] = int(os.environ.get("INBOX_APP_PORT", "8020"))
DATA_DIR: Final[Path] = Path(os.environ.get("INBOX_DATA_DIR", "data/.apps/inbox"))

APP_DISPLAY_NAME: Final[str] = "Inbox"
APP_DESCRIPTION: Final[str] = (
    "The workspace's notifications, kept so that one sent while nobody is looking waits, and one viewed anywhere "
    "clears everywhere."
)
HEALTH_PATH: Final[str] = "/api/health"

ROUTE_TABLE: RouteTable = {
    ("GET", HEALTH_PATH): RouteModels(response_model=HealthResponse),
}


def create_app() -> Flask:
    app = Flask("inbox_app", static_folder=None)
    install_request_guard(app, exempt_rules=frozenset())
    register_api_schema_route(
        app, DEFAULT_API_SCHEMA_PATH, title=APP_DISPLAY_NAME, description=APP_DESCRIPTION, route_table=ROUTE_TABLE
    )

    @app.get(HEALTH_PATH)
    def health() -> ResponseReturnValue:
        """Whether the app is up."""
        return model_response(HealthResponse(status="ok"))

    return app


def main() -> None:
    setup_logging(level=os.environ.get("INBOX_APP_LOG_LEVEL", "INFO"))
    app = create_app()
    logger.info("Serving the inbox app at http://{}:{}/, keeping its data in {}", HOST, PORT, DATA_DIR)
    run_simple(HOST, PORT, app, threaded=True, use_reloader=False, use_debugger=False)


if __name__ == "__main__":
    main()
