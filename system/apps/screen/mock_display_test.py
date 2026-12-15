from pydantic import Field

from imbue.imbue_common.mutable_model import MutableModel
from screen.errors import WindowGoneError
from screen.errors import WindowToolError
from screen.interfaces import DisplayConnectionInterface
from screen.primitives import XPropertyValue
from screen.primitives import XWindowId


class FakeDisplayServer(MutableModel):
    """An X server whose window properties the test sets, and which the test can take down and bring back: a
    connection opened to an earlier run of it no longer answers."""

    root_properties: dict[str, XPropertyValue] = Field(
        default_factory=dict, description="The root window's properties by name"
    )
    window_properties: dict[str, dict[str, XPropertyValue]] = Field(
        default_factory=dict,
        description="Each window's properties by name, by window id; a window absent here is gone",
    )
    is_up: bool = Field(default=True, description="Whether the server runs")
    run_count: int = Field(default=1, description="How many times the server was started")
    opened_count: int = Field(default=0, description="How many connections were opened")
    closed_count: int = Field(default=0, description="How many of them were closed")

    def connect(self, display: str) -> DisplayConnectionInterface:
        if not self.is_up:
            raise WindowToolError(f"could not open {display}: no server")
        self.opened_count = self.opened_count + 1
        return FakeDisplayConnection(server=self, server_run=self.run_count)

    def stop(self) -> None:
        self.is_up = False

    def start(self) -> None:
        self.is_up = True
        self.run_count = self.run_count + 1


class FakeDisplayConnection(DisplayConnectionInterface):
    """A connection to the fake server, answering from its properties for as long as the run of the server it was
    opened to lasts."""

    server: FakeDisplayServer = Field(frozen=True, description="The server the connection was opened to")
    server_run: int = Field(frozen=True, description="The run of the server the connection belongs to")
    is_closed: bool = Field(default=False, description="Whether the connection was closed")

    def _check(self) -> None:
        if self.is_closed or not self.server.is_up or self.server.run_count != self.server_run:
            raise WindowToolError("the display no longer answers on this connection")

    def read_root_property(self, property_name: str) -> XPropertyValue | None:
        self._check()
        return self.server.root_properties.get(property_name)

    def read_window_property(self, window_id: XWindowId, property_name: str) -> XPropertyValue | None:
        self._check()
        properties = self.server.window_properties.get(str(window_id))
        if properties is None:
            raise WindowGoneError(f"window {window_id} is gone")
        return properties.get(property_name)

    def close(self) -> None:
        if not self.is_closed:
            self.server.closed_count = self.server.closed_count + 1
        self.is_closed = True
