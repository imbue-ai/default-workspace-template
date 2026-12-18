"""The inbox app: the workspace's notifications, kept as its data, with the routes senders inside the workspace post
to and the owner's clients read and clear them through.

Services run from /home/user/workspace (the repo root). The app keeps everything under ``INBOX_DATA_DIR``
(``data/.apps/inbox`` by default).

- Listen address: bind ``HOST`` and ``PORT``, which default to the loopback address and this app's assigned port
  but honor ``INBOX_APP_HOST`` and ``INBOX_APP_PORT``, so a preview can boot on a spare port beside the live one.

This is a synchronous Flask app served by the threaded Werkzeug server, on an origin of its own. It serves version 1
of the inbox's contract under ``/api/notifications/v1/``; every refusal it answers there is ``{"detail", "code"}``,
and any other path under ``/api/notifications/`` answers 404 ``NOT_FOUND``, which callers read as no inbox.
"""

import os
import threading
from collections.abc import Callable
from collections.abc import Sequence
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final
from typing import assert_never

from flask import Flask
from flask import Response
from flask import jsonify
from flask import request
from flask.typing import ResponseReturnValue
from loguru import logger
from pydantic import BaseModel
from pydantic import Field
from pydantic import PrivateAttr
from werkzeug.exceptions import MethodNotAllowed
from werkzeug.exceptions import NotFound
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.serving import BaseWSGIServer
from werkzeug.serving import make_server

from imbue.app_sdk.api_schema import AlternateResponse
from imbue.app_sdk.api_schema import DEFAULT_API_SCHEMA_PATH
from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.api_schema import register_api_schema_route
from imbue.app_sdk.request_guard import install_request_guard
from imbue.app_sdk.routes import model_response
from imbue.imbue_common.logging import setup_logging
from imbue.imbue_common.mutable_model import MutableModel
from inbox_app.callers import refuse_unless_inside_the_workspace
from inbox_app.callers import refuse_unless_owner
from inbox_app.data_types import AddAnswer
from inbox_app.data_types import AddRequest
from inbox_app.data_types import CapReachedRefusal
from inbox_app.data_types import ChatReadRequest
from inbox_app.data_types import DismissAllAnswer
from inbox_app.data_types import DismissAllRequest
from inbox_app.data_types import DismissAnswer
from inbox_app.data_types import DismissRequest
from inbox_app.data_types import HealthResponse
from inbox_app.data_types import InboxRefusal
from inbox_app.data_types import ListAnswer
from inbox_app.data_types import RefusalCode
from inbox_app.data_types import ViewRequest
from inbox_app.data_types import ViewedCountAnswer
from inbox_app.errors import CallerRefusedError
from inbox_app.errors import InvalidValueError
from inbox_app.errors import InvalidValueKind
from inbox_app.settings import SettingsFile
from inbox_app.store import CapReachedError
from inbox_app.store import InboxStorageError
from inbox_app.store import InboxStore
from inbox_app.store import StaleCursorError
from inbox_app.values import read_agent_message
from inbox_app.values import read_chat_read
from inbox_app.values import read_list_query
from inbox_app.values import read_notification_id
from inbox_app.values import read_notification_ids

# The variables a preview sets, as the app's manifest names them under [preview] env.
HOST_ENV_VAR: Final[str] = "INBOX_APP_HOST"
PORT_ENV_VAR: Final[str] = "INBOX_APP_PORT"
DATA_DIR_ENV_VAR: Final[str] = "INBOX_DATA_DIR"
DEFAULT_DATA_DIR: Final[Path] = Path("data/.apps/inbox")
HOST: Final[str] = os.environ.get(HOST_ENV_VAR, "127.0.0.1")
PORT: Final[int] = int(os.environ.get(PORT_ENV_VAR, "8020"))
DATA_DIR: Final[Path] = Path(os.environ.get(DATA_DIR_ENV_VAR, str(DEFAULT_DATA_DIR)))
SETTINGS_FILE_NAME: Final[str] = "settings.toml"
SWEEP_INTERVAL_SECONDS: Final[float] = 3600

APP_DISPLAY_NAME: Final[str] = "Inbox"
APP_DESCRIPTION: Final[str] = (
    "The workspace's notifications, kept so that one sent while nobody is looking waits, and one viewed anywhere "
    "clears everywhere."
)
HEALTH_PATH: Final[str] = "/api/health"
NOTIFICATIONS_PATH_PREFIX: Final[str] = "/api/notifications/"
ENTRIES_PATH: Final[str] = "/api/notifications/v1/entries"
CHAT_READS_PATH: Final[str] = "/api/notifications/v1/chat-reads"
VIEWS_PATH: Final[str] = "/api/notifications/v1/views"
DISMISS_PATH: Final[str] = "/api/notifications/v1/dismiss"
DISMISS_ALL_PATH: Final[str] = "/api/notifications/v1/dismiss-all"
# Any add within the contract's sizes fits, however its characters are escaped: about 13,200 code points, at most 12
# bytes each as Python's default JSON escaping writes an emoji.
MAX_BODY_BYTES: Final[int] = 256 * 1024

_STATUS_BY_REFUSAL_CODE: Final[dict[RefusalCode, int]] = {
    RefusalCode.INVALID_REQUEST: 400,
    RefusalCode.IN_WORKSPACE_ONLY: 403,
    RefusalCode.OWNER_ONLY: 403,
    RefusalCode.NOT_FOUND: 404,
    RefusalCode.TOO_LARGE: 413,
    RefusalCode.OVER_LIMIT: 422,
    RefusalCode.CAP_REACHED: 429,
    RefusalCode.STORAGE_FAILED: 500,
}


def _refusal_model(code: RefusalCode) -> type[InboxRefusal]:
    return CapReachedRefusal if code is RefusalCode.CAP_REACHED else InboxRefusal


def _route_models(
    response_model: type[BaseModel], request_model: type[BaseModel] | None, refusal_codes: Sequence[RefusalCode]
) -> RouteModels:
    """A route's entry in the table: what it answers, the body its view reads itself with the readers of
    inbox_app.values (so members it does not know are ignored), and each refusal it can answer."""
    refusals = {
        (_STATUS_BY_REFUSAL_CODE[code], _refusal_model(code)): AlternateResponse(
            status=_STATUS_BY_REFUSAL_CODE[code], model=_refusal_model(code)
        )
        for code in refusal_codes
    }
    return RouteModels(
        request_model=request_model,
        response_model=response_model,
        alternate_responses=tuple(refusals.values()),
        is_body_parsed_by_view=request_model is not None,
    )


_SENDER_REPORT_REFUSALS: Final[tuple[RefusalCode, ...]] = (
    RefusalCode.INVALID_REQUEST,
    RefusalCode.IN_WORKSPACE_ONLY,
    RefusalCode.TOO_LARGE,
    RefusalCode.STORAGE_FAILED,
)
_OWNER_CHANGE_REFUSALS: Final[tuple[RefusalCode, ...]] = (
    RefusalCode.INVALID_REQUEST,
    RefusalCode.OWNER_ONLY,
    RefusalCode.TOO_LARGE,
    RefusalCode.STORAGE_FAILED,
)

ROUTE_TABLE: RouteTable = {
    ("GET", HEALTH_PATH): RouteModels(response_model=HealthResponse),
    ("POST", ENTRIES_PATH): _route_models(
        AddAnswer,
        AddRequest,
        (
            RefusalCode.INVALID_REQUEST,
            RefusalCode.IN_WORKSPACE_ONLY,
            RefusalCode.TOO_LARGE,
            RefusalCode.OVER_LIMIT,
            RefusalCode.CAP_REACHED,
            RefusalCode.STORAGE_FAILED,
        ),
    ),
    ("POST", CHAT_READS_PATH): _route_models(ViewedCountAnswer, ChatReadRequest, _SENDER_REPORT_REFUSALS),
    ("POST", VIEWS_PATH): _route_models(ViewedCountAnswer, ViewRequest, _SENDER_REPORT_REFUSALS),
    ("GET", ENTRIES_PATH): _route_models(ListAnswer, None, (RefusalCode.INVALID_REQUEST, RefusalCode.OWNER_ONLY)),
    ("POST", DISMISS_PATH): _route_models(DismissAnswer, DismissRequest, _OWNER_CHANGE_REFUSALS),
    ("POST", DISMISS_ALL_PATH): _route_models(DismissAllAnswer, DismissAllRequest, _OWNER_CHANGE_REFUSALS),
}


def _request_body() -> object:
    """The request's body as JSON, or None when it is not JSON."""
    # force=True: a script and curl alike may post without a JSON content type.
    return request.get_json(force=True, silent=True)


def _read_member(body: object, name: str) -> object:
    """A member of a body that must be a JSON object; None when the object lacks it."""
    if not isinstance(body, dict):
        raise InvalidValueError(InvalidValueKind.MALFORMED, "the body is not one JSON object")
    return body.get(name)


def _read_listed_through(body: object) -> str:
    listed_through = _read_member(body, "listed_through")
    if not isinstance(listed_through, str):
        raise InvalidValueError(InvalidValueKind.MALFORMED, "listed_through is a cursor, '' for none")
    return listed_through


def _refusal_response(refusal: InboxRefusal) -> Response:
    """A refusal under its code's status. Logged by its code alone: a detail may quote what the caller sent."""
    status = _STATUS_BY_REFUSAL_CODE[refusal.code]
    logger.warning("Refused {} {}: {}", request.method, request.path, refusal.code)
    if request.url_rule is None:
        # No route matched, so there is no table entry to answer through.
        response = jsonify(refusal.model_dump(mode="json"))
        response.status_code = status
        return response
    return model_response(refusal, status)


def _answer_caller_refused(error: CallerRefusedError) -> Response:
    return _refusal_response(InboxRefusal(detail=error.detail, code=error.code))


def _answer_invalid_value(error: InvalidValueError) -> Response:
    match error.kind:
        case InvalidValueKind.MALFORMED:
            code = RefusalCode.INVALID_REQUEST
        case InvalidValueKind.OVER_LIMIT:
            code = RefusalCode.OVER_LIMIT
        case _ as unreachable:
            assert_never(unreachable)
    return _refusal_response(InboxRefusal(detail=error.detail, code=code))


def _answer_stale_cursor(error: StaleCursorError) -> Response:
    return _refusal_response(InboxRefusal(detail=str(error), code=RefusalCode.INVALID_REQUEST))


def _answer_cap_reached(error: CapReachedError) -> Response:
    return _refusal_response(CapReachedRefusal(detail=str(error), code=RefusalCode.CAP_REACHED, limit=error.limit))


def _answer_storage_failed(error: InboxStorageError) -> Response:
    return _refusal_response(InboxRefusal(detail=str(error), code=RefusalCode.STORAGE_FAILED))


def _answer_too_large(error: RequestEntityTooLarge) -> Response:
    return _refusal_response(
        InboxRefusal(detail=f"The body is over {MAX_BODY_BYTES} bytes.", code=RefusalCode.TOO_LARGE)
    )


def _answer_not_served(error: NotFound | MethodNotAllowed) -> ResponseReturnValue:
    """Under the contract's prefix, a version, an operation or a method this app does not serve is one answer, 404
    ``NOT_FOUND``, which senders and clients read as no inbox; elsewhere, Flask's own."""
    if not request.path.startswith(NOTIFICATIONS_PATH_PREFIX):
        return error
    return _refusal_response(
        InboxRefusal(
            detail="This inbox serves no such version or operation of its contract.", code=RefusalCode.NOT_FOUND
        )
    )


class InboxSweeper(MutableModel):
    """Sweeps the inbox on a daemon thread: once as it starts, then every interval."""

    sweep: Callable[[], None] = Field(frozen=True, description="One sweep of the inbox: InboxStore.sweep")
    interval_seconds: float = Field(frozen=True, gt=0, description="How long after one sweep the next runs")
    _stop: threading.Event = PrivateAttr(default_factory=threading.Event)
    _thread: threading.Thread | None = PrivateAttr(default=None)

    def start(self) -> None:
        if self._thread is not None:
            return
        thread = threading.Thread(target=self._sweep_until_stopped, daemon=True, name="inbox-sweeper")
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        """Stop sweeping, waiting for a sweep under way to finish."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    @property
    def is_alive(self) -> bool:
        """Whether the sweeper's thread is running: false before it starts, after it stops, and after an error
        ended it."""
        return self._thread is not None and self._thread.is_alive()

    def _sweep_until_stopped(self) -> None:
        try:
            self._sweep_once()
            while not self._stop.wait(timeout=self.interval_seconds):
                self._sweep_once()
        finally:
            if not self._stop.is_set():
                # The error itself goes to the thread's exception hook, after this line.
                logger.error(
                    "The inbox's sweeper stopped on an error: retention is not applied until the app restarts"
                )

    def _sweep_once(self) -> None:
        try:
            self.sweep()
        except InboxStorageError as e:
            # What was written stands, and the next sweep finishes the rest.
            logger.warning("Failed to sweep the inbox ({}); sweeping again in {} seconds", e, self.interval_seconds)


def bind_then_start_sweeping(
    app: Flask, sweeper: InboxSweeper, bind: Callable[[Flask], BaseWSGIServer]
) -> BaseWSGIServer:
    """Take the app's port, then start sweeping. A second copy of the app cannot take the port the live one holds,
    so it fails before it changes the live data."""
    server = bind(app)
    sweeper.start()
    return server


def create_app(store: InboxStore, sweeper: InboxSweeper | None = None) -> Flask:
    app = Flask("inbox_app", static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = MAX_BODY_BYTES
    install_request_guard(app, exempt_rules=frozenset())
    register_api_schema_route(
        app, DEFAULT_API_SCHEMA_PATH, title=APP_DISPLAY_NAME, description=APP_DESCRIPTION, route_table=ROUTE_TABLE
    )
    app.register_error_handler(CallerRefusedError, _answer_caller_refused)
    app.register_error_handler(InvalidValueError, _answer_invalid_value)
    app.register_error_handler(StaleCursorError, _answer_stale_cursor)
    app.register_error_handler(CapReachedError, _answer_cap_reached)
    app.register_error_handler(InboxStorageError, _answer_storage_failed)
    app.register_error_handler(RequestEntityTooLarge, _answer_too_large)
    app.register_error_handler(NotFound, _answer_not_served)
    app.register_error_handler(MethodNotAllowed, _answer_not_served)

    @app.get(HEALTH_PATH)
    def health() -> ResponseReturnValue:
        """Whether the app is up, and whether its sweeper is running."""
        return model_response(HealthResponse(status="ok", sweeper_alive=None if sweeper is None else sweeper.is_alive))

    @app.post(ENTRIES_PATH)
    def add_entry() -> ResponseReturnValue:
        """Add an agent message (senders inside the workspace only)."""
        refuse_unless_inside_the_workspace()
        return model_response(store.add(read_agent_message(_request_body())))

    @app.get(ENTRIES_PATH)
    def list_entries() -> ResponseReturnValue:
        """List each id changed after the cursor `after`, at most `limit` (the owner only)."""
        refuse_unless_owner()
        after, limit = read_list_query(request.args.get("after"), request.args.get("limit"))
        return model_response(store.list(after, limit))

    @app.post(CHAT_READS_PATH)
    def report_chat_read() -> ResponseReturnValue:
        """View each entry of a chat sent at or before the owner looked at it (senders inside the workspace only)."""
        refuse_unless_inside_the_workspace()
        chat_id, looked_at = read_chat_read(_request_body())
        return model_response(store.read_chat(chat_id, looked_at))

    @app.post(VIEWS_PATH)
    def report_view() -> ResponseReturnValue:
        """View one entry, or remember the view of an id not held yet (senders inside the workspace only)."""
        refuse_unless_inside_the_workspace()
        notification_id = read_notification_id(_read_member(_request_body(), "notification_id"))
        return model_response(store.view_by_workspace(notification_id))

    @app.post(DISMISS_PATH)
    def dismiss() -> ResponseReturnValue:
        """View each named entry, and remember each id with no entry as dismissed (the owner only)."""
        refuse_unless_owner()
        return model_response(store.dismiss(read_notification_ids(_request_body())))

    @app.post(DISMISS_ALL_PATH)
    def dismiss_all() -> ResponseReturnValue:
        """View every entry that arrived at or before the cursor of the client's last listing (the owner only)."""
        refuse_unless_owner()
        return model_response(store.dismiss_all(_read_listed_through(_request_body())))

    return app


def _now_in_utc() -> datetime:
    return datetime.now(timezone.utc)


def open_inbox_store(directory: Path) -> InboxStore:
    """The inbox kept in ``directory``, with the settings file beside it and the clock of the machine."""
    return InboxStore.open(directory, SettingsFile(path=directory / SETTINGS_FILE_NAME), _now_in_utc)


def _bind_listen_address(app: Flask) -> BaseWSGIServer:
    return make_server(HOST, PORT, app, threaded=True)


def main() -> None:
    setup_logging(level=os.environ.get("INBOX_APP_LOG_LEVEL", "INFO"))
    store = open_inbox_store(DATA_DIR)
    sweeper = InboxSweeper(sweep=store.sweep, interval_seconds=SWEEP_INTERVAL_SECONDS)
    # The first sweep runs as the app comes up, so a workspace stopped for weeks is swept as it comes back.
    server = bind_then_start_sweeping(create_app(store, sweeper), sweeper, _bind_listen_address)
    logger.info("Serving the inbox app at http://{}:{}/, keeping its data in {}", HOST, PORT, DATA_DIR)
    server.serve_forever()


if __name__ == "__main__":
    main()
