"""What the library does through something injectable: drive latchkey's sign-in flow, run one of its read-only
queries for the JSON it prints, ask whether the Screen answers, and tell the time and wait."""

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.mngr_latchkey.core import SignInMethod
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
    def auth_browser_by_method(
        self, service_name: str, method: SignInMethod
    ) -> tuple[bool, str]:
        """Sign in to the service by a method it has beside its own sign-in, as the desktop does, in the sandbox's
        browser; ``(is_stored, detail)``."""

    @abstractmethod
    def auth_browser_in_own_browser(
        self, service_name: str, state_payload: str, account: str | None
    ) -> tuple[bool, str]:
        """Sign in to the service in the owner's own browser: latchkey hands the authorization address to
        ``xdg-open``, carries ``state_payload`` in its ``state``, and waits for the callback on loopback;
        ``(is_stored, detail)``.

        Raises:
            LatchkeyError: for a service that cannot be signed in to this way, before anything is run.
        """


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
    """The wall clock and the pause between polls: the claim watcher reads the claim's end against it, and the
    sign-in program waits on it for the browser's window (``page_focus``)."""

    @abstractmethod
    def now(self) -> float:
        """Unix seconds."""

    @abstractmethod
    def pause(self, seconds: float) -> None:
        """Wait about ``seconds``."""


class BrowserWindowInterface(MutableModel, ABC):
    """The sign-in browser's window on the Screen's display, reached with the display's own tools."""

    @abstractmethod
    def is_shown(self) -> bool:
        """Whether a browser window is on the display.

        Raises:
            BrowserWindowError: when the display cannot be asked.
        """

    @abstractmethod
    def move_keyboard_into_page(self) -> None:
        """Move Chromium's keyboard focus from its omnibox into the page (``page_focus``).

        Raises:
            BrowserWindowError: when the key could not be sent.
        """


class ScreenProbeInterface(MutableModel, ABC):
    """Asks whether the sandbox's Screen is up."""

    @abstractmethod
    def is_healthy(self) -> bool:
        """Whether the Screen's health route answers."""
