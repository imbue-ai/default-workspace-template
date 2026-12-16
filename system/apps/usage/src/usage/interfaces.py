"""What the page's queries read from outside the store: list prices, and the workspace's accounts, apps and links."""

from abc import ABC, abstractmethod
from collections.abc import Mapping

from imbue.imbue_common.mutable_model import MutableModel

from usage.data_types import Accounts, ModelPrice


class PriceSourceInterface(MutableModel, ABC):
    """Where list prices come from."""

    @abstractmethod
    def price(self, model: str | None) -> ModelPrice | None:
        """The model's list price; None when the table does not list it (or there is no table)."""


class WorkspaceInterface(MutableModel, ABC):
    """The workspace lookups every request reads."""

    @abstractmethod
    def accounts(self) -> Accounts:
        """The accounts the chat app lists."""

    @abstractmethod
    def app_names(self) -> frozenset[str]:
        """The names of the registered apps."""

    @abstractmethod
    def links(self) -> Mapping[str, str | None]:
        """Where the chat, routines and each app are (``chat``, ``routines``, ``app:<name>``); None when not reachable."""

    @abstractmethod
    def prices(self) -> PriceSourceInterface:
        """The list prices replies with no reported cost are estimated at."""


class IngestStatusInterface(MutableModel, ABC):
    """Whether the ingest is reading its sources, which the page and the health probe show; shared across threads."""

    @abstractmethod
    def record_failure(self, reason: str) -> None:
        """Note that the ingest's last attempt failed, and why."""

    @abstractmethod
    def record_success(self) -> None:
        """Note that the ingest's last attempt read its sources."""

    @abstractmethod
    def stopped_reason(self) -> str | None:
        """Why the ingest is not reading, while its last attempt failed; None while it reads."""
