"""The sandbox's service: the fixed set of routes the web client drives one sign-in through.

    GET  /health            to anyone: 200 and the sign-in methods it runs once the Screen answers too, 503 until then
    PUT  /session           install the session (the key, the browser state, the fingerprint settings)
    POST /sign-in           start a sign-in
    GET  /sign-in           how the sign-in stands
    POST /sign-in/callback  hand latchkey the callback of a sign-in in the owner's own browser
    POST /sign-in/cancel    end a running sign-in
    GET  /result            the account a sign-in stored and the store that holds it
    GET  /browser-state     the browser state the sign-in left

Every route but the health one needs ``Authorization: Bearer <the control token>``, whose SHA-256 the claim watcher
installs: the digest is read for each request, and a sandbox nobody has claimed admits no one. The service runs no
command a caller names. It answers a browser's permission check for the web client's origin alone, sets no cookie,
and logs no body, no token and no key.

A sandbox that was created with a callback payload offers a sign-in in the owner's own browser beside the one in its
own, and says so in its answer to the session.
"""

import base64
import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from http import HTTPStatus
from pathlib import Path
from typing import Final

from flask import Flask, Response, jsonify, request
from flask.typing import ResponseReturnValue
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from imbue.mngr_latchkey.core import SIGN_IN_METHODS_BY_SERVICE
from loguru import logger
from pydantic import Field
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from auth_sandbox.callback import parse_callback_parameters
from auth_sandbox.errors import (
    RequestBodyError,
    ServiceConfigurationError,
    SessionError,
    SignInRequestError,
)
from auth_sandbox.interfaces import ScreenProbeInterface
from auth_sandbox.primitives import CHROME_ORIGIN_ENV_VAR, HEALTH_ROUTE
from auth_sandbox.session import parse_session
from auth_sandbox.sign_in import offered_sign_in_browsers, parse_sign_in_request
from auth_sandbox.sign_in_session import (
    SandboxSession,
    SessionRefusedError,
    SignInResultMissingError,
)

SESSION_ROUTE: Final[str] = "/session"
SIGN_IN_ROUTE: Final[str] = "/sign-in"
SIGN_IN_CALLBACK_ROUTE: Final[str] = "/sign-in/callback"
SIGN_IN_CANCEL_ROUTE: Final[str] = "/sign-in/cancel"
RESULT_ROUTE: Final[str] = "/result"
BROWSER_STATE_ROUTE: Final[str] = "/browser-state"

# A session carries the browser state a machine hands out, of up to 2 MiB, as base64.
SESSION_BODY_LIMIT_BYTES: Final[int] = 6 * 1024 * 1024
# Every other body is a few fields and, at most, one service's registration.
DEFAULT_BODY_LIMIT_BYTES: Final[int] = 64 * 1024
# The methods a healthy sandbox says it can sign in to each service by, beside the service's own sign-in. A sign-in
# request ignores a field it does not know, so a web client names a method only to a sandbox that lists it for the
# service: a sandbox from before methods would take the request and run the service's own sign-in in its place.
SIGN_IN_METHODS: Final[dict[str, list[str]]] = {
    service: sorted(method.value for method in methods)
    for service, methods in SIGN_IN_METHODS_BY_SERVICE.items()
}

ALLOWED_METHODS: Final[str] = "GET, POST, PUT"
ALLOWED_HEADERS: Final[str] = "Authorization, Content-Type"
# How long a browser may keep the answer to its permission check, so that asking how a sign-in stands once a second
# is not two requests each time.
PREFLIGHT_MAX_AGE_SECONDS: Final[int] = 600

_BEARER_PREFIX: Final[str] = "Bearer "
_SHA256_HEX_PATTERN: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{64}")
_ORIGIN_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"https?://[A-Za-z0-9.-]+(:[0-9]+)?"
)


class RefusalCode(UpperCaseStrEnum):
    """The refusals of the service itself; the session's own are ``SessionRefusalCode``."""

    UNAUTHORIZED = "UNAUTHORIZED"
    BAD_REQUEST = "BAD_REQUEST"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ServiceSettings(FrozenModel):
    """What the service is told at start."""

    control_token_sha256_path: Path = Field(
        description="The file holding the lower-case hex SHA-256 of the control token, absent until the sandbox is claimed"
    )
    chrome_origin: str = Field(
        description="The web client's origin, the one a browser's permission check is answered for"
    )
    callback_payload: str | None = Field(
        default=None,
        description=(
            "What a sign-in in the owner's own browser hands latchkey for the authorization request's state; None"
            " for a sandbox created with none, which offers no such sign-in"
        ),
    )


def chrome_origin_from_environ(environ: Mapping[str, str]) -> str:
    """The web client's origin as the connector passed it at create.

    Raises:
        ServiceConfigurationError: when it is missing or is more than a bare origin.
    """
    origin = environ.get(CHROME_ORIGIN_ENV_VAR, "")
    if _ORIGIN_PATTERN.fullmatch(origin) is None:
        raise ServiceConfigurationError(
            f"{CHROME_ORIGIN_ENV_VAR} must be a bare origin, with no path or trailing slash"
        )
    return origin


def read_control_token_sha256(path: Path) -> str | None:
    """The control token's digest as the file holds it now, or None when no one may be admitted: no file (the
    sandbox is not claimed yet), or one that cannot be read or is not a digest (logged)."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        logger.error("The control token digest at {} cannot be read: {}", path, e)
        return None
    if _SHA256_HEX_PATTERN.fullmatch(text) is None:
        logger.error(
            "The control token digest at {} is not 64 lower-case hex digits", path
        )
        return None
    return text


@pure
def is_control_token(control_token_sha256: str, authorization: str | None) -> bool:
    """Whether an ``Authorization`` header carries the token the digest is of, compared in constant time."""
    if authorization is None or not authorization.startswith(_BEARER_PREFIX):
        return False
    token = authorization[len(_BEARER_PREFIX) :]
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return hmac.compare_digest(digest, control_token_sha256)


def _refusal(
    status: HTTPStatus, code: str, error: str, detail: str | None = None
) -> tuple[Response, int]:
    return jsonify({"code": code, "error": error, "detail": detail}), status.value


def _read_json_object(limit_bytes: int) -> dict[str, object]:
    """The JSON object a request's body holds; a request with no body holds an empty one."""
    request.max_content_length = limit_bytes
    try:
        raw = request.get_data()
    except RequestEntityTooLarge as e:
        raise RequestBodyError(f"the body is larger than {limit_bytes} bytes") from e
    if not raw:
        return {}
    try:
        document = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise RequestBodyError("the body is not valid JSON") from e
    if not isinstance(document, dict):
        raise RequestBodyError("the body must be a JSON object")
    return document


def _encode(content: bytes) -> str:
    return base64.b64encode(content).decode("ascii")


def build_app(
    session: SandboxSession,
    settings: ServiceSettings,
    screen_probe: ScreenProbeInterface,
) -> Flask:
    """The service over one sandbox's session."""
    app = Flask(__name__)
    sign_in_browsers = offered_sign_in_browsers(settings.callback_payload)

    @app.before_request
    def admit() -> ResponseReturnValue | None:
        if request.method == "OPTIONS":
            # A browser's permission check carries no token; what it may do next is in the headers every answer
            # gets below, and only for the web client's origin.
            return Response(status=HTTPStatus.NO_CONTENT.value)
        if request.path == HEALTH_ROUTE:
            return None
        control_token_sha256 = read_control_token_sha256(
            settings.control_token_sha256_path
        )
        if control_token_sha256 is None or not is_control_token(
            control_token_sha256, request.headers.get("Authorization")
        ):
            return _refusal(
                HTTPStatus.UNAUTHORIZED,
                RefusalCode.UNAUTHORIZED,
                "The control token of this sandbox is required.",
            )
        return None

    @app.after_request
    def stamp(response: Response) -> Response:
        response.headers.add("Vary", "Origin")
        response.headers["Cache-Control"] = "no-store"
        if request.headers.get("Origin") == settings.chrome_origin:
            response.headers["Access-Control-Allow-Origin"] = settings.chrome_origin
            if request.method == "OPTIONS":
                response.headers["Access-Control-Allow-Methods"] = ALLOWED_METHODS
                response.headers["Access-Control-Allow-Headers"] = ALLOWED_HEADERS
                response.headers["Access-Control-Max-Age"] = str(
                    PREFLIGHT_MAX_AGE_SECONDS
                )
        return response

    @app.errorhandler(SessionRefusedError)
    def refuse_for_the_session(error: SessionRefusedError) -> ResponseReturnValue:
        return _refusal(HTTPStatus.CONFLICT, error.code, str(error))

    @app.errorhandler(RequestBodyError)
    @app.errorhandler(SessionError)
    @app.errorhandler(SignInRequestError)
    def refuse_the_body(error: ValueError) -> ResponseReturnValue:
        return _refusal(
            HTTPStatus.BAD_REQUEST,
            RefusalCode.BAD_REQUEST,
            "The request is not one this route takes.",
            str(error),
        )

    @app.errorhandler(HTTPException)
    def refuse_the_route(error: HTTPException) -> ResponseReturnValue:
        if error.code == HTTPStatus.NOT_FOUND.value:
            return _refusal(
                HTTPStatus.NOT_FOUND,
                RefusalCode.NOT_FOUND,
                "This sandbox serves nothing there.",
            )
        if error.code == HTTPStatus.METHOD_NOT_ALLOWED.value:
            return _refusal(
                HTTPStatus.METHOD_NOT_ALLOWED,
                RefusalCode.METHOD_NOT_ALLOWED,
                "This route does not take that method.",
            )
        return _refusal(
            HTTPStatus.BAD_REQUEST,
            RefusalCode.BAD_REQUEST,
            "The request is not one this sandbox takes.",
        )

    @app.errorhandler(SignInResultMissingError)
    def refuse_without_a_result(
        error: SignInResultMissingError,
    ) -> ResponseReturnValue:
        logger.error("A sign-in succeeded but its result cannot be read: {}", error)
        return _refusal(
            HTTPStatus.INTERNAL_SERVER_ERROR,
            RefusalCode.INTERNAL_ERROR,
            "The sandbox failed to answer.",
            "The sign-in's result cannot be read.",
        )

    @app.errorhandler(Exception)
    def refuse_after_a_failure(error: Exception) -> ResponseReturnValue:
        # Only the kind and the place: a message may quote what the request carried.
        logger.error(
            "A request to {} failed with {}", request.path, type(error).__name__
        )
        return _refusal(
            HTTPStatus.INTERNAL_SERVER_ERROR,
            RefusalCode.INTERNAL_ERROR,
            "The sandbox failed to answer.",
        )

    @app.get(HEALTH_ROUTE)
    def health() -> ResponseReturnValue:
        # The one readiness signal a caller outside the sandbox has: the Screen's own health route is behind its
        # gate, so this answers for both.
        if not screen_probe.is_healthy():
            return jsonify({}), HTTPStatus.SERVICE_UNAVAILABLE.value
        return jsonify({"sign_in_methods": SIGN_IN_METHODS})

    @app.put(SESSION_ROUTE)
    def put_session() -> ResponseReturnValue:
        session.install(parse_session(_read_json_object(SESSION_BODY_LIMIT_BYTES)))
        # A sandbox from before it offered a second browser answers an empty object here, which a web client reads
        # as the sandbox's browser alone.
        return jsonify(
            {"sign_in_browsers": [browser.value for browser in sign_in_browsers]}
        )

    @app.post(SIGN_IN_ROUTE)
    def post_sign_in() -> ResponseReturnValue:
        session.start_sign_in(
            parse_sign_in_request(
                _read_json_object(DEFAULT_BODY_LIMIT_BYTES), sign_in_browsers
            )
        )
        return jsonify({}), HTTPStatus.ACCEPTED.value

    @app.get(SIGN_IN_ROUTE)
    def get_sign_in() -> ResponseReturnValue:
        status = session.sign_in_status()
        return jsonify(
            {
                "state": status.state.value,
                "account": status.account,
                "detail": status.detail,
                "browser": status.browser.value,
                "authorization_url": status.authorization_url,
            }
        )

    @app.post(SIGN_IN_CALLBACK_ROUTE)
    def post_sign_in_callback() -> ResponseReturnValue:
        session.deliver_callback(
            parse_callback_parameters(_read_json_object(DEFAULT_BODY_LIMIT_BYTES))
        )
        return jsonify({})

    @app.post(SIGN_IN_CANCEL_ROUTE)
    def post_sign_in_cancel() -> ResponseReturnValue:
        _read_json_object(DEFAULT_BODY_LIMIT_BYTES)
        session.cancel_sign_in()
        return jsonify({})

    @app.get(RESULT_ROUTE)
    def get_result() -> ResponseReturnValue:
        result = session.result()
        return jsonify(
            {
                "account": result.account,
                "bundle": {
                    "store": _encode(result.store),
                    "data_format_version": _encode(result.data_format_version),
                },
            }
        )

    @app.get(BROWSER_STATE_ROUTE)
    def get_browser_state() -> ResponseReturnValue:
        browser_state = session.browser_state()
        return jsonify(
            {"browser_state": None if browser_state is None else _encode(browser_state)}
        )

    return app
