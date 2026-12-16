import time
from collections.abc import Mapping
from typing import Any
from typing import Final
from typing import TypeVar

from app_manifest.primitives import AppName
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.pure import pure
from loguru import logger
from pydantic import Field

from workspace_layout.agent_identity import AGENT_REQUESTER_APP_NAME
from workspace_layout.agent_identity import chat_id_from_environment
from workspace_layout.answers import ClientView
from workspace_layout.answers import DesktopOpAnswer
from workspace_layout.answers import InventoryClient
from workspace_layout.answers import InventoryDocument
from workspace_layout.answers import OpenAnswer
from workspace_layout.answers import ShowAnswer
from workspace_layout.answers import TransientOpAnswer
from workspace_layout.answers import parse_answer
from workspace_layout.answers import parse_listing
from workspace_layout.errors import ShellRefusedOpError
from workspace_layout.errors import ShellUnreachableError
from workspace_layout.errors import WindowPoppedOutError
from workspace_layout.feed import BubblePost
from workspace_layout.feed import ChatsActivityReport
from workspace_layout.interfaces import ShellLayoutInterface
from workspace_layout.ops import ClientActivityReport
from workspace_layout.ops import FirstChatSuggestionReport
from workspace_layout.ops import NavigateArgs
from workspace_layout.ops import NavigateBody
from workspace_layout.ops import OpBody
from workspace_layout.ops import OpenArgs
from workspace_layout.ops import OpenBody
from workspace_layout.ops import OpRequester
from workspace_layout.ops import PlaceArgs
from workspace_layout.ops import PlaceBody
from workspace_layout.ops import ProviderActivityReport
from workspace_layout.ops import RefreshAppArgs
from workspace_layout.ops import RefreshAppBody
from workspace_layout.ops import RefreshArgs
from workspace_layout.ops import RefreshWindowBody
from workspace_layout.ops import ShowArgs
from workspace_layout.ops import ShowBody
from workspace_layout.ops import WindowArgs
from workspace_layout.ops import WindowOpBody
from workspace_layout.ops import op_request_body
from workspace_layout.primitives import LayoutOp
from workspace_layout.records import DesktopView
from workspace_layout.roster import RosterDocument
from workspace_layout.shell_url import BUBBLES_ROUTE
from workspace_layout.shell_url import CHATS_ACTIVITY_ROUTE
from workspace_layout.shell_url import CLIENT_ACTIVITY_ROUTE
from workspace_layout.shell_url import CLIENTS_ROUTE
from workspace_layout.shell_url import DESKTOPS_ROUTE
from workspace_layout.shell_url import FIRST_CHAT_ACTIVITY_ROUTE
from workspace_layout.shell_url import INVENTORY_ROUTE
from workspace_layout.shell_url import LAYOUT_OP_ROUTE
from workspace_layout.shell_url import POPPED_OUT_REFUSAL_STATUS
from workspace_layout.shell_url import PROVIDER_ACTIVITY_ROUTE
from workspace_layout.shell_url import ROSTER_ROUTE
from workspace_layout.transport import HTTP_SUCCESS_RANGE
from workspace_layout.transport import exchange_with_shell
from workspace_layout.transport import refusal_detail

AGENT_REQUESTER_APP: Final[AppName] = AppName(AGENT_REQUESTER_APP_NAME)

# The shell answers every one of these from memory and its state files; past this a request is suspicious.
SHELL_REQUEST_SLOW_SECONDS: Final[float] = 0.5
# CLEANUP: drop this, ``_post_quietly``'s ``is_route_newer_than_some_shells`` and the tests of a shell without the
# provider-activity and first-chat-activity routes once every workspace's shell runs a build that has them (any
# released after them).
# What a shell answers a POST to a route it does not have: not found, or, since its page answers a GET of every
# path, method not allowed.
_NO_SUCH_ROUTE_STATUSES: Final[frozenset[int]] = frozenset({404, 405})

_Answer = TypeVar("_Answer", bound=FrozenModel)


class ShellResponse(FrozenModel):
    """One answer of the shell as it came: the status, and the body as a JSON object or else its text."""

    status_code: int = Field(description="The HTTP status")
    body: dict[str, Any] | str = Field(description="The body parsed as a JSON object, else its text")

    @property
    def is_success(self) -> bool:
        return self.status_code in HTTP_SUCCESS_RANGE


def request_shell(method: str, url: str, body: Mapping[str, Any] | None, timeout_seconds: float) -> ShellResponse:
    """One request to a shell route, answered as it came; raises ShellUnreachableError when it could not be made
    (refused, timed out, or cut off)."""
    status_code, answered = exchange_with_shell(method, url, body, timeout_seconds)
    return ShellResponse(status_code=status_code, body=answered)


def requester_from_environment() -> OpRequester | None:
    """The calling agent's own chat as an op's requester, or None outside an agent: ``MINDS_CHAT_ID`` from the chat
    app that created the agent, else the agent's own id (an agent created any other way is its own chat)."""
    chat_id = chat_id_from_environment()
    if chat_id is None:
        return None
    return OpRequester(app=AGENT_REQUESTER_APP, marker=chat_id)


class ShellLayoutClient(ShellLayoutInterface):
    """The shell over loopback: its client list, its desktops, its client-activity log, and its op route."""

    shell_url: str = Field(frozen=True, description="The shell's base URL, without a trailing slash")
    requester: OpRequester | None = Field(frozen=True, description="Who every op says asked; None for nobody")
    timeout_seconds: float = Field(frozen=True, description="How long one request may take before it is abandoned")
    op_timeout_seconds: float | None = Field(
        default=None,
        frozen=True,
        description="How long one op may take before it is abandoned; None for timeout_seconds",
    )

    def _request(
        self,
        method: str,
        route: str,
        body: Mapping[str, Any] | None,
        described: str,
        timeout_seconds: float | None = None,
    ) -> ShellResponse:
        url = f"{self.shell_url}{route}"
        started_at = time.monotonic()
        try:
            response = request_shell(
                method, url, body, self.timeout_seconds if timeout_seconds is None else timeout_seconds
            )
        except ShellUnreachableError as e:
            raise ShellUnreachableError(f"Could not reach the shell at {url} for the {described}: {e}") from e
        elapsed = time.monotonic() - started_at
        if elapsed > SHELL_REQUEST_SLOW_SECONDS:
            logger.warning("Asked the shell for the {} slowly, in {:.1f}s", described, elapsed)
        if not response.is_success:
            detail = refusal_detail(response.body)
            refusal = (
                WindowPoppedOutError if response.status_code == POPPED_OUT_REFUSAL_STATUS else ShellRefusedOpError
            )
            raise refusal(
                f"The shell refused the {described} ({response.status_code}): {detail}",
                status_code=response.status_code,
                detail=detail,
            )
        return response

    def post_op(self, body: OpBody, model: type[_Answer], timeout_seconds: float | None = None) -> _Answer:
        """Post one op under this client's requester and read the shell's answer as ``model``."""
        asked = body.model_copy_update(to_update(body.field_ref().requester, self.requester))
        op_timeout_seconds = self.op_timeout_seconds if timeout_seconds is None else timeout_seconds
        answered = self._request("POST", LAYOUT_OP_ROUTE, op_request_body(asked), asked.op, op_timeout_seconds).body
        return parse_answer(model, answered, asked.op)

    def show(self, args: ShowArgs) -> ShowAnswer:
        return self.post_op(ShowBody(args=args), ShowAnswer)

    def open(self, args: OpenArgs) -> OpenAnswer:
        return self.post_op(OpenBody(args=args), OpenAnswer)

    def focus(self, args: WindowArgs) -> DesktopOpAnswer:
        return self.post_op(WindowOpBody(op=LayoutOp.FOCUS, args=args), DesktopOpAnswer)

    def navigate(self, args: NavigateArgs) -> DesktopOpAnswer:
        return self.post_op(NavigateBody(args=args), DesktopOpAnswer)

    def place(self, args: PlaceArgs) -> DesktopOpAnswer:
        return self.post_op(PlaceBody(args=args), DesktopOpAnswer)

    def close(self, args: WindowArgs) -> DesktopOpAnswer:
        return self.post_op(WindowOpBody(op=LayoutOp.CLOSE, args=args), DesktopOpAnswer)

    def refresh(self, args: RefreshArgs) -> TransientOpAnswer:
        if isinstance(args, RefreshAppArgs):
            return self.post_op(RefreshAppBody(args=args), TransientOpAnswer)
        return self.post_op(RefreshWindowBody(args=args), TransientOpAnswer)

    def inventory(self, timeout_seconds: float | None = None) -> InventoryDocument:
        """The inventory document (desktop contracts.md section 5.5)."""
        body = self._request("GET", INVENTORY_ROUTE, None, "inventory", timeout_seconds).body
        return parse_answer(InventoryDocument, body, "inventory")

    def connected_clients(self) -> list[ClientView]:
        body = self._request("GET", CLIENTS_ROUTE, None, "client list").body
        return [
            client for client in parse_listing(InventoryClient, body, "clients", "client list") if client.is_connected
        ]

    def desktops(self) -> list[DesktopView]:
        body = self._request("GET", DESKTOPS_ROUTE, None, "desktops").body
        return parse_listing(DesktopView, body, "desktops", "desktops")

    def roster(self) -> RosterDocument:
        body = self._request("GET", ROSTER_ROUTE, None, "roster").body
        return parse_answer(RosterDocument, body, "roster")

    def record_client_activity(self, report: ClientActivityReport) -> None:
        self._post_quietly(CLIENT_ACTIVITY_ROUTE, report, "client activity")

    def record_provider_activity(self, report: ProviderActivityReport) -> None:
        self._post_quietly(PROVIDER_ACTIVITY_ROUTE, report, "provider activity", is_route_newer_than_some_shells=True)

    def record_first_chat_suggestion(self, report: FirstChatSuggestionReport) -> None:
        self._post_quietly(
            FIRST_CHAT_ACTIVITY_ROUTE, report, "a first-chat suggestion", is_route_newer_than_some_shells=True
        )

    def post_bubble(self, bubble: BubblePost) -> None:
        self._post_quietly(BUBBLES_ROUTE, bubble, "a bubble")

    def report_chats_activity(self, report: ChatsActivityReport) -> None:
        self._post_quietly(CHATS_ACTIVITY_ROUTE, report, "the chats' activity")

    def _post_quietly(
        self, route: str, body: FrozenModel, described: str, is_route_newer_than_some_shells: bool = False
    ) -> None:
        """A best-effort post. The shell may be down or restarting, and the caller keeps working without it, so an
        unreachable or failing shell is a debug log; one that refuses the body is a warning, since the two apps
        disagree about its shape. A shell with no such route is a debug log too when the route is one a shell
        still running an older build lacks."""
        try:
            self._request("POST", route, body.model_dump(mode="json"), f"{described} report")
        except ShellUnreachableError as e:
            logger.debug("Skipped reporting {}: {}", described, e)
        except ShellRefusedOpError as e:
            if is_route_newer_than_some_shells and e.status_code in _NO_SUCH_ROUTE_STATUSES:
                logger.debug("Skipped reporting {}: the shell has no route for it: {}", described, e)
            elif e.status_code < 500:
                logger.warning("Reported {} and the shell refused it: {}", described, e)
            else:
                logger.debug("Reported {} and the shell failed: {}", described, e)


@pure
def _no_shell_error(described: str) -> ShellUnreachableError:
    return ShellUnreachableError(f"No shell is connected to {described}")


class DisconnectedShell(ShellLayoutInterface):
    """A shell with nobody connected and nothing to show on: the stand-in where no shell is wired."""

    def show(self, args: ShowArgs) -> ShowAnswer:
        raise _no_shell_error(f"show {args.path} to client {args.client}")

    def open(self, args: OpenArgs) -> OpenAnswer:
        page = args.path if args.path is not None else f"launch path {args.launch or 'default'}"
        raise _no_shell_error(f"open {page} of {args.app}")

    def focus(self, args: WindowArgs) -> DesktopOpAnswer:
        raise _no_shell_error(f"focus window {args.window}")

    def navigate(self, args: NavigateArgs) -> DesktopOpAnswer:
        raise _no_shell_error(f"navigate window {args.window}")

    def place(self, args: PlaceArgs) -> DesktopOpAnswer:
        raise _no_shell_error(f"place window {args.window}")

    def close(self, args: WindowArgs) -> DesktopOpAnswer:
        raise _no_shell_error(f"close window {args.window}")

    def refresh(self, args: RefreshArgs) -> TransientOpAnswer:
        target = f"app {args.app}" if isinstance(args, RefreshAppArgs) else f"window {args.window}"
        raise _no_shell_error(f"refresh {target}")

    def connected_clients(self) -> list[ClientView]:
        return []

    def desktops(self) -> list[DesktopView]:
        return []

    def record_client_activity(self, report: ClientActivityReport) -> None:
        return None

    def record_provider_activity(self, report: ProviderActivityReport) -> None:
        return None

    def record_first_chat_suggestion(self, report: FirstChatSuggestionReport) -> None:
        return None

    def roster(self) -> RosterDocument:
        raise _no_shell_error("list the roster")

    def post_bubble(self, bubble: BubblePost) -> None:
        return None

    def report_chats_activity(self, report: ChatsActivityReport) -> None:
        return None
