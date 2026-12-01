"""The browser sign-in: what the desktop's Approve does, in the sandbox, and how the sign-in program tells the
service that it ended.

The service starts one sign-in as a program of its own and reads its outcome from a file the program writes as its
last act. A sign-in has succeeded only when the sandbox's store then holds exactly one account of the service: that
account is the one the web client carries to the workspace's machine.

A GitHub sign-in authorizes the GitHub app Imbue Studio provides, whose tokens reach only the users and
organizations the app is installed on. So an account it stored is held until the app is installed for it, with the
app's page on the Screen meanwhile, and an account whose app is not installed in time is removed again: it could do
nothing on the machine, and would read as connected there.
"""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final, assert_never

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from imbue.mngr_latchkey.core import (
    GITHUB_SERVICE_NAME,
    LATCHKEY_AUTH_OPTION_BROWSER,
    LATCHKEY_CREDENTIAL_TYPE_OAUTH,
    STUDIO_GITHUB_APP_INSTALL_URL,
)
from imbue.mngr_latchkey.github_app import GithubAppInstallationOutcome
from loguru import logger
from pydantic import Field, JsonValue, ValidationError

from auth_sandbox.errors import (
    LatchkeyCommandError,
    RegistrationRefusedError,
    SignInRequestError,
)
from auth_sandbox.interfaces import (
    ClockInterface,
    LatchkeyRunnerInterface,
    SignInLatchkeyInterface,
)
from auth_sandbox.runtime_files import write_private_file
from auth_sandbox.store_queries import describe_service, stored_accounts

# Latchkey's alphabet for a service's name. The name becomes an argument of the sign-in program and of latchkey,
# so nothing that could read as an option or span lines is let through.
_SERVICE_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"[a-z0-9][a-z0-9_-]*")
_MAX_SERVICE_NAME_LENGTH: Final[int] = 300
_MAX_ACCOUNT_LENGTH: Final[int] = 300
_NO_CREDENTIAL_STORED: Final[str] = "latchkey stored no credential"
# How latchkey's listing of the stored accounts names the kind of credential an account holds.
_CREDENTIAL_TYPE_FIELD: Final[str] = "credentialType"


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
def parse_sign_in_request(document: Mapping[str, object]) -> SignInRequest:
    """Parse the body that starts a sign-in; a field it does not know is ignored.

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
    return SignInRequest(
        service=service,
        account=account,
        is_new_account=is_new_account,
        registration=registration,
    )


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


@pure
def is_signed_in_through_github_app(
    service_name: str,
    # One account of the service, as latchkey lists it.
    stored_account: JsonValue,
) -> bool:
    """Whether a stored account holds the tokens of the GitHub app, which reach nothing until the app is installed.

    A GitHub account that holds a token latchkey created is of another credential type and has no installations to
    wait on, and no other service signs in through an app of this kind.
    """
    return (
        service_name == GITHUB_SERVICE_NAME
        and isinstance(stored_account, Mapping)
        and stored_account.get(_CREDENTIAL_TYPE_FIELD) == LATCHKEY_CREDENTIAL_TYPE_OAUTH
    )


def _failed(detail: str) -> SignInOutcome:
    return SignInOutcome(is_signed_in=False, account=None, detail=detail)


def _hold_until_github_app_is_installed(
    latchkey: SignInLatchkeyInterface,
    account: str,
    clock: ClockInterface,
    # When the sign-in has to have ended, in unix seconds.
    deadline: float,
) -> SignInOutcome:
    """Have the owner install the GitHub app the account authorized, and say how the sign-in ended with that.

    An account whose sign-in is given up on is removed from the store, so that a later sign-in in the same sandbox
    again leaves exactly one account there.
    """
    installation = latchkey.wait_for_github_app_installation(
        account, max(deadline - clock.now(), 0.0)
    )
    match installation:
        case (
            GithubAppInstallationOutcome.INSTALLED
            | GithubAppInstallationOutcome.NOT_CHECKED
        ):
            return SignInOutcome(is_signed_in=True, account=account, detail=None)
        case (
            GithubAppInstallationOutcome.NOT_INSTALLED
            | GithubAppInstallationOutcome.CANCELLED
        ):
            is_cleared, clear_detail = latchkey.clear_account(
                GITHUB_SERVICE_NAME, account
            )
            if not is_cleared:
                logger.error(
                    "The account {!r} of {} could not be removed: {}",
                    account,
                    GITHUB_SERVICE_NAME,
                    clear_detail,
                )
            if installation == GithubAppInstallationOutcome.CANCELLED:
                return _failed(
                    "The sign-in was ended before the Imbue Studio GitHub app was installed."
                )
            return _failed(
                f"The Imbue Studio GitHub app was not installed for '{account}' in time. Install it at"
                f" {STUDIO_GITHUB_APP_INSTALL_URL} and sign in again."
            )
        case _ as unreachable:
            assert_never(unreachable)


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
    clock: ClockInterface,
    # When the sign-in has to have ended, in unix seconds: what bounds a wait on the owner after the browser's.
    deadline: float,
) -> SignInOutcome:
    """Run one browser sign-in against the sandbox's store and say how it ended.

    The config merge keeps the template's browser entry. A service the machine registered itself is written into
    the config first, so latchkey can describe it and sign in to it. A new account's sign-in removes the browser
    state the session installed before the browser starts. A GitHub account that was signed in to through the
    GitHub app is then held until that app is installed for it.

    Raises:
        MissingMaterialError: when ``latchkey`` itself cannot be run.
        LatchkeyError: when the sandbox's latchkey config cannot be read as one.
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
    if request.is_new_account:
        browser_state_path.unlink(missing_ok=True)
    is_stored, detail = latchkey.auth_browser(
        request.service, account_for_browser_sign_in(services_info, request.account)
    )
    if not is_stored:
        return _failed(detail or _NO_CREDENTIAL_STORED)
    try:
        accounts = stored_accounts(
            runner, latchkey_binary, environment, request.service
        )
    except LatchkeyCommandError as e:
        return _failed(str(e))
    outcome = outcome_for_stored_accounts(request.service, accounts)
    if outcome.account is None or not is_signed_in_through_github_app(
        request.service, accounts[outcome.account]
    ):
        return outcome
    return _hold_until_github_app_is_installed(
        latchkey, outcome.account, clock, deadline
    )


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
