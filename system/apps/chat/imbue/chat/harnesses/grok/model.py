"""grok's model catalog: the chat offers no model choice, and sends held messages now without a restart."""

from typing import Final

from imbue.chat.harnesses.model import HarnessCatalog
from imbue.chat.harnesses.model import PickerMode
from imbue.chat.harnesses.model import SwitchMode

GROK_CATALOG: Final[HarnessCatalog] = HarnessCatalog(
    options=(),
    switch_mode=SwitchMode.EAGER_THEN_RECONCILE,
    picker_mode=PickerMode.LIST,
    powered_by_text="Powered by Grok Build",
    native_atomic_shoulder_tap_possible=True,
)
