"""What the library does through something injectable: drive latchkey's sign-in flow, run one of its read-only
queries for the JSON it prints, show a page on the Screen, ask whether the Screen answers, and tell the time and
wait."""

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.mngr_latchkey.github_app import GithubAppInstallationOutcome
from pydantic import Field, JsonValue


class SignInLatchkeyInterface(MutableModel, ABC):
    """The subset of ``imbue.mngr_latchkey`` a browser sign-in uses."""

    @abstractmethod
    def initialize(self) -> None:
        """Write minds' part of ``config.json`` (its merge keeps the browser entry)."""

    @abstractmethod
    def register_service(
        self, service_name: str, registration: Mapping[str, JsonValue]
    ) -> None:
        """Write a service the workspace's machine registered itself into ``config.json``, held to its own origin.

        Raises:
            RegistrationRefusedError: when the registration is not one a machine could have made.
        """

    @abstractmethod
    def auth_browser(self, service_name: str, account: str | None) -> tuple[bool, str]:
        """Run the browser sign-in with the desktop's preparation sequence; ``(is_stored, detail)``."""

    @abstractmethod
    def wait_for_github_app_installation(
        self, account: str, timeout_seconds: float
    ) -> GithubAppInstallationOutcome:
        """Hold a GitHub sign-in until the app ``account`` authorized is installed for it, with the app's page on the
        Screen while it is not; the wait ends early when the sign-in program is told to stop."""

    @abstractmethod
    def clear_account(self, service_name: str, account: str) -> tuple[bool, str]:
        """Remove one stored account from the sandbox's store; ``(is_cleared, detail)``."""


class FinishedCommand(FrozenModel):
    """What a finished ``latchkey`` invocation left behind."""

    returncode: int = Field(description="The process exit code")
    stdout: str = Field(description="What it printed on stdout")
    stderr: str = Field(description="What it printed on stderr")


class LatchkeyRunnerInterface(MutableModel, ABC):
    """Runs one ``latchkey`` invocation; the store's key travels in the environment, never in ``argv``."""

    @abstractmethod
    def run(
        self, argv: Sequence[str], environment: Mapping[str, str]
    ) -> FinishedCommand:
        """Run ``argv`` to completion with no stdin."""


class ClockInterface(MutableModel, ABC):
    """The wall clock the claim watcher reads the claim's end against, and its pause between polls."""

    @abstractmethod
    def now(self) -> float:
        """Unix seconds."""

    @abstractmethod
    def pause(self, seconds: float) -> None:
        """Wait about ``seconds``."""


class ScreenBrowserInterface(MutableModel, ABC):
    """Shows a page on the Screen, in the browser a sign-in ran in."""

    @abstractmethod
    def open_page(self, url: str) -> bool:
        """Open ``url`` in a browser window on the Screen, without waiting for it to load; whether a browser was
        started for it."""

    @abstractmethod
    def close(self) -> None:
        """Close the browser a page was opened in, if one still runs."""


class ScreenProbeInterface(MutableModel, ABC):
    """Asks whether the sandbox's Screen is up."""

    @abstractmethod
    def is_healthy(self) -> bool:
        """Whether the Screen's health route answers."""
