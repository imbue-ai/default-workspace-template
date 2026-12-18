from typing import Final

from pydantic import Field

from imbue.imbue_common.model_update import to_update
from screen.data_types import ActiveWindow
from screen.data_types import XWindow
from screen.data_types import XWindowHints
from screen.errors import WindowToolError
from screen.interfaces import WindowToolsInterface
from screen.primitives import XWindowId
from screen.windows import MAXIMIZED_STATES

# A window that sets no hint and that the window manager keeps no state for.
_PLAIN_HINTS: Final[XWindowHints] = XWindowHints(role=None, window_types=(), is_transient=False, states=())


class FakeWindowTools(WindowToolsInterface):
    """A display whose windows, hints and active title the test sets, with a window manager that maximizes on
    request unless told to ignore it; any call can be made to fail."""

    windows: list[XWindow] = Field(default_factory=list, description="What the list answers")
    active_window_id: str | None = Field(default=None, description="The id of the window the title poll finds active")
    connection_drop_count: int = Field(default=0, description="How often the kept connection was let go of")
    activated: list[str] = Field(default_factory=list, description="Every window id raised, in order")
    hints: dict[str, XWindowHints] = Field(
        default_factory=dict, description="Each window's hints by id; a window with none here is a plain one"
    )
    hints_read: list[str] = Field(default_factory=list, description="Every window id whose hints were read, in order")
    maximized: list[str] = Field(default_factory=list, description="Every window id maximized, in order")
    is_maximize_ignored: bool = Field(
        default=False, description="Whether the window manager leaves a window it is asked to maximize as it is"
    )
    failing_calls: set[str] = Field(default_factory=set, description="The methods that raise WindowToolError")

    def _check(self, call: str) -> None:
        if call in self.failing_calls:
            raise WindowToolError(f"{call}: refused")

    def list_windows(self) -> list[XWindow]:
        self._check("list_windows")
        return list(self.windows)

    def active_window(self) -> ActiveWindow | None:
        self._check("active_window")
        return next(
            (
                ActiveWindow(id=window.id, window_class=window.window_class, title=window.title)
                for window in self.windows
                if window.id == self.active_window_id
            ),
            None,
        )

    def drop_connection(self) -> None:
        self.connection_drop_count = self.connection_drop_count + 1

    def activate_window(self, window_id: XWindowId) -> None:
        self._check("activate_window")
        self.activated.append(str(window_id))

    def window_hints(self, window_id: XWindowId) -> XWindowHints:
        self._check("window_hints")
        self.hints_read.append(str(window_id))
        return self.hints.get(str(window_id), _PLAIN_HINTS)

    def maximize_window(self, window_id: XWindowId) -> None:
        self._check("maximize_window")
        self.maximized.append(str(window_id))
        if self.is_maximize_ignored:
            return
        hints = self.hints.get(str(window_id), _PLAIN_HINTS)
        states = (*hints.states, *sorted(MAXIMIZED_STATES - set(hints.states)))
        self.hints[str(window_id)] = hints.model_copy_update(to_update(hints.field_ref().states, states))
