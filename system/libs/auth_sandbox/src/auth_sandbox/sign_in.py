"""The browser sign-in: what the desktop's Approve does, in the sandbox, and how the sign-in program tells the
service that it ended.

The service starts one sign-in as a program of its own and reads its outcome from a file the program writes as its
last act. A sign-in has succeeded only when the sandbox's store then holds exactly one account of the service: that
account is the one the web client carries to the workspace's machine.

A sign-in runs in one of two browsers. The sandbox's is the one the Screen streams. The owner's own is the one the
web client runs in: latchkey then only builds the authorization address and exchanges the code, and the owner logs
in where their passwords and passkeys are.
"""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final, assert_never

from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from imbue.mngr_latchkey.core import (
    LATCHKEY_AUTH_OPTION_BROWSER,
    SIGN_IN_METHODS_BY_SERVICE,
    SignInMethod,
)
from loguru import logger
from pydantic import Field, JsonValue, ValidationError

from auth_sandbox.errors import (
    LatchkeyCommandError,
    MissingMaterialError,
    RegistrationRefusedError,
    SignInRequestError,
)
from auth_sandbox.interfaces import LatchkeyRunnerInterface, SignInLatchkeyInterface
from auth_sandbox.runtime_files import write_private_file
from auth_sandbox.store_queries import describe_service, stored_accounts

# Latchkey's alphabet for a service's name. The name becomes an argument of the sign-in program and of latchkey,
# so nothing that could read as an option or span lines is let through.
_SERVICE_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"[a-z0-9][a-z0-9_-]*")
_MAX_SERVICE_NAME_LENGTH: Final[int] = 300
_MAX_ACCOUNT_LENGTH: Final[int] = 300
_NO_CREDENTIAL_STORED: Final[str] = "latchkey stored no credential"


class SignInBrowser(UpperCaseStrEnum):
    """The browser the owner logs in to the service in."""

    SANDBOX = "SANDBOX"
    OWN = "OWN"


class SignInRequest(FrozenModel):
    """What starts a sign-in."""

    service: str = Field(description="The service to sign in to")
    account: str | None = Field(
        description="The account the owner picked, named to latchkey only for a service that cannot tell who logged in"
    )
    is_new_account: bool = Field(
        description="Whether the browser starts without the state the session installed"
    )
    registration: dict[str, JsonValue] | None = Field(
        description="How the machine's catalog describes the service, for one the machine registered itself"
    )
    method: SignInMethod | None = Field(
        description="The way to sign in to the service in place of its own sign-in, or None for its own"
    )
    browser: SignInBrowser = Field(
        description="Whether the owner logs in in the sandbox's browser or in their own"
    )


class SignInOutcome(FrozenModel):
    """How a sign-in ended, as the sign-in program tells the service."""

    is_signed_in: bool = Field(
        description="Whether the store now holds exactly one account of the service"
    )
    account: str | None = Field(description="That account, when the sign-in succeeded")
    detail: str | None = Field(
        description="Why the sign-in failed, in latchkey's words where it gave any"
    )


@pure
def offered_sign_in_browsers(
    callback_payload: str | None,
) -> tuple[SignInBrowser, ...]:
    """The browsers a sandbox signs in through: its own always, and the owner's when it was created with what such
    a sign-in hands latchkey for the authorization request's ``state``."""
    if callback_payload is None:
        return (SignInBrowser.SANDBOX,)
    return (SignInBrowser.SANDBOX, SignInBrowser.OWN)


@pure
def parse_sign_in_request(
    document: Mapping[str, object], offered_browsers: tuple[SignInBrowser, ...]
) -> SignInRequest:
    """Parse the body that starts a sign-in; a field it does not know is ignored.

    ``method`` and ``browser`` may each be left out, by a web client from before the sandbox took one: the method
    is then null and the browser the sandbox's.

    Raises:
        SignInRequestError: when the object is not that shape, naming the field and never its value.
    """
    service = document.get("service")
    if (
        not isinstance(service, str)
        or len(service) > _MAX_SERVICE_NAME_LENGTH
        or _SERVICE_NAME_PATTERN.fullmatch(service) is None
    ):
        raise SignInRequestError("'service' must be a service's name")
    account = document.get("account")
    if account is not None and (
        not isinstance(account, str)
        or not account
        or len(account) > _MAX_ACCOUNT_LENGTH
        or not account.isprintable()
        or account.startswith("-")
    ):
        raise SignInRequestError("'account' must be an account's name or null")
    is_new_account = document.get("is_new_account")
    if not isinstance(is_new_account, bool):
        raise SignInRequestError("'is_new_account' must be true or false")
    registration = document.get("registration")
    if registration is not None and not isinstance(registration, dict):
        raise SignInRequestError("'registration' must be an object or null")
    method = _parse_method(document.get("method"), service)
    browser = _parse_browser(document.get("browser"), offered_browsers, method)
    return SignInRequest(
        service=service,
        account=account,
        is_new_account=is_new_account,
        registration=registration,
        method=method,
        browser=browser,
    )


@pure
def _parse_method(named: object, service: str) -> SignInMethod | None:
    """The sign-in method a request names, which has to be one the service has.

    Raises:
        SignInRequestError: when it is not, naming the field and never its value.
    """
    if named is None:
        return None
    methods = SIGN_IN_METHODS_BY_SERVICE.get(service, frozenset())
    if isinstance(named, str) and named in {method.value for method in methods}:
        return SignInMethod(named)
    raise SignInRequestError("'method' must be a sign-in method of the service or null")


@pure
def _parse_browser(
    named: object,
    offered_browsers: tuple[SignInBrowser, ...],
    method: SignInMethod | None,
) -> SignInBrowser:
    """The browser a request names, which has to be one the sandbox offers.

    A sign-in by a method runs in the sandbox's browser alone: latchkey's sign-in for the owner's own browser takes
    a service and no method.

    Raises:
        SignInRequestError: when it is not, naming the field and never its value.
    """
    if named is None:
        return SignInBrowser.SANDBOX
    if not isinstance(named, str) or named not in {
        browser.value for browser in SignInBrowser
    }:
        raise SignInRequestError(
            f"'browser' must be {SignInBrowser.SANDBOX.value} or {SignInBrowser.OWN.value}"
        )
    browser = SignInBrowser(named)
    if browser not in offered_browsers:
        raise SignInRequestError(
            "'browser' must be one of the sign-in browsers this sandbox offers"
        )
    if browser == SignInBrowser.OWN and method is not None:
        raise SignInRequestError(
            f"'browser' must be {SignInBrowser.SANDBOX.value} for a sign-in by a method"
        )
    return browser


@pure
def offers_browser_sign_in(services_info: Mapping[str, JsonValue]) -> bool:
    """Whether latchkey's description of a service (``services info --offline``) offers a browser sign-in.

    A description that names no ``authOptions`` (``{}`` for a service latchkey does not know) offers one, as
    ``LatchkeyServiceInfo.is_browser_auth_supported`` reads it on the desktop: only a service that lists its options
    and leaves the browser out takes typed credentials instead.
    """
    auth_options = services_info.get("authOptions")
    if not isinstance(auth_options, list) or not auth_options:
        return True
    return LATCHKEY_AUTH_OPTION_BROWSER in auth_options


@pure
def account_for_browser_sign_in(
    services_info: Mapping[str, JsonValue], account: str | None
) -> str | None:
    """The account to name to latchkey's browser sign-in: none for a service that tells who logged in.

    Such a service stores the credential under the account it detects and refuses a named account its store does not
    hold, which the sandbox's fresh store never does; only a service whose description says it cannot detect the
    account (``capabilities.detectsLoginAccount`` false) takes the account the user picked.
    """
    capabilities = services_info.get("capabilities")
    is_login_account_detected = not (
        isinstance(capabilities, Mapping)
        and capabilities.get("detectsLoginAccount") is False
    )
    return None if is_login_account_detected else account


@pure
def outcome_for_stored_accounts(
    service_name: str, accounts: Mapping[str, JsonValue]
) -> SignInOutcome:
    """A sign-in whose credential latchkey stored succeeded only if the store holds exactly one account of the
    service, which is then the account the web client carries to the machine."""
    if len(accounts) != 1:
        return SignInOutcome(
            is_signed_in=False,
            account=None,
            detail=(
                f"The sign-in finished, but the sandbox holds {len(accounts)} accounts of {service_name}, so it is"
                " not known which one it stored."
            ),
        )
    (account,) = accounts
    return SignInOutcome(is_signed_in=True, account=account, detail=None)


def _failed(detail: str) -> SignInOutcome:
    return SignInOutcome(is_signed_in=False, account=None, detail=detail)


def _describe_for_sign_in(
    runner: LatchkeyRunnerInterface,
    latchkey_binary: str,
    environment: Mapping[str, str],
    service_name: str,
) -> dict[str, JsonValue]:
    """What latchkey knows of the service. A description latchkey fails to give is ``{}``, which signs in through
    the browser, as the desktop does when ``services info`` has no answer."""
    try:
        return describe_service(runner, latchkey_binary, environment, service_name)
    except LatchkeyCommandError as e:
        logger.error("{}; signing in through the browser", e)
        return {}


def run_sign_in(
    request: SignInRequest,
    latchkey: SignInLatchkeyInterface,
    runner: LatchkeyRunnerInterface,
    latchkey_binary: str,
    environment: Mapping[str, str],
    browser_state_path: Path,
    callback_payload: str | None,
) -> SignInOutcome:
    """Run one browser sign-in against the sandbox's store and say how it ended.

    The config merge keeps the template's browser entry. A service the machine registered itself is written into
    the config first, so latchkey can describe it and sign in to it. A new account's sign-in in the sandbox's
    browser removes the browser state the session installed before the browser starts. A sign-in in the owner's own
    browser opens none here, so it removes nothing, and hands latchkey ``callback_payload``.

    Raises:
        MissingMaterialError: when ``latchkey`` itself cannot be run, or a sign-in in the owner's own browser is
            asked of a sandbox that was created with no payload for one.
        LatchkeyError: when the sandbox's latchkey config cannot be read as one, or the service is one that cannot
            be signed in to in the owner's own browser.
    """
    latchkey.initialize()
    if request.registration is not None:
        try:
            latchkey.register_service(request.service, request.registration)
        except RegistrationRefusedError as e:
            return _failed(str(e))
    services_info = _describe_for_sign_in(
        runner, latchkey_binary, environment, request.service
    )
    if not offers_browser_sign_in(services_info):
        return _failed(
            f"{request.service} takes typed credentials, which are sent to the workspace's machine and not to a"
            " sign-in browser."
        )
    match request.browser:
        case SignInBrowser.OWN:
            if callback_payload is None:
                raise MissingMaterialError(
                    "this sandbox was created with no payload for a sign-in in the owner's own browser"
                )
            is_stored, detail = latchkey.auth_browser_in_own_browser(
                request.service,
                callback_payload,
                account_for_browser_sign_in(services_info, request.account),
            )
        case SignInBrowser.SANDBOX:
            if request.is_new_account:
                browser_state_path.unlink(missing_ok=True)
            if request.method is not None:
                is_stored, detail = latchkey.auth_browser_by_method(
                    request.service, request.method
                )
            else:
                is_stored, detail = latchkey.auth_browser(
                    request.service,
                    account_for_browser_sign_in(services_info, request.account),
                )
        case _ as unreachable:
            assert_never(unreachable)
    if not is_stored:
        return _failed(detail or _NO_CREDENTIAL_STORED)
    try:
        accounts = stored_accounts(
            runner, latchkey_binary, environment, request.service
        )
    except LatchkeyCommandError as e:
        return _failed(str(e))
    return outcome_for_stored_accounts(request.service, accounts)


def write_outcome(path: Path, outcome: SignInOutcome) -> None:
    """Leave the outcome where the service reads it, whole or not at all."""
    write_private_file(path, outcome.model_dump_json().encode("utf-8"))


def read_outcome(path: Path) -> SignInOutcome | None:
    """The outcome a sign-in program left, or None when it left none it could have written."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        logger.error("The sign-in's outcome at {} cannot be read: {}", path, e)
        return None
    try:
        return SignInOutcome.model_validate_json(text)
    except ValidationError as e:
        logger.error(
            "The sign-in's outcome at {} is malformed: {} errors", path, e.error_count()
        )
        return None
