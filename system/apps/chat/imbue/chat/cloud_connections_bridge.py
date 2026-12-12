"""What the cloud-connection routes borrow from the router: a chat's agent, its restart, and a message to it.

The routes live in ``cloud_connections_endpoints`` and the router in ``server``; the app state holds the
router's bridge between them, so neither module imports the other.
"""

from abc import ABC
from abc import abstractmethod
from collections.abc import Callable

from flask import Response

from imbue.chat.agent_discovery import AgentInfo
from imbue.imbue_common.mutable_model import MutableModel


class ChatSendRefusedError(RuntimeError):
    """The chat could not take a message the cloud-connection routes sent it."""


class CloudConnectionsChatBridge(MutableModel, ABC):
    """The router's side of the cloud-connection routes."""

    @abstractmethod
    def find_agent(self, chat_id: str) -> AgentInfo | None:
        """The agent ``chat_id`` runs on, or None for an id that names no chat."""

    @abstractmethod
    def refuse_restart(self, chat_id: str, agent_info: AgentInfo) -> Response | None:
        """The answer for a chat whose agent must not be restarted now, or None."""

    @abstractmethod
    def restarting(self, chat_id: str, work: Callable[[AgentInfo, Callable[[], str]], Response]) -> Response:
        """Run ``work`` as the restart of the chat's agent the request asks for, and answer what it answers. A chat a
        switch is in flight on, or with no agent, gets its refusal and ``work`` does not run. Else ``work`` is given
        the agent the chat has once the restart is in flight, and that agent's restart, which returns the messages
        queued for it and raises AgentRestartError; the chat's recurrence calls are refused until ``work`` returns."""

    @abstractmethod
    def send(self, chat_id: str, text: str) -> None:
        """Send the chat's agent a message through the ordinary send path; raises ChatSendRefusedError."""
