"""The limits the connector's inbox puts on what a workspace sends (its README, "Notification inbox"), and the
fitting of a notification's inbox copy to them. The desktop copy is never fitted."""

import re
from collections.abc import Mapping
from typing import Final

MAX_TITLE_LENGTH: Final = 200
MAX_MESSAGE_LENGTH: Final = 2000
MAX_DESTINATION_PAIRS: Final = 10
MAX_DESTINATION_KEY_LENGTH: Final = 100
MAX_DESTINATION_VALUE_LENGTH: Final = 1000
MAX_ID_LENGTH: Final = 128

# 1 to 128 characters from A-Za-z0-9._:-, starting with a letter or digit: the rule for a notification id and a
# chat id alike. It also keeps an id safe to use as a file name.
ID_PATTERN: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")

_ELLIPSIS: Final = "…"


def is_valid_id(value: str) -> bool:
    """Whether ``value`` passes the connector's id rule."""
    # fullmatch, since $ would also accept a trailing newline.
    return ID_PATTERN.fullmatch(value) is not None


def trim_text(text: str, limit: int) -> str:
    """``text`` cut to at most ``limit`` characters, its last one an ellipsis when it was cut."""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + _ELLIPSIS


def destination_for_inbox(
    destination: Mapping[str, str] | None,
) -> dict[str, str] | None:
    """The destination as the inbox takes it, or None when it is over the limits: a cut destination would open the
    wrong page, so one that does not fit is not sent at all."""
    if destination is None or len(destination) > MAX_DESTINATION_PAIRS:
        return None
    for key, value in destination.items():
        if not 1 <= len(key) <= MAX_DESTINATION_KEY_LENGTH:
            return None
        if len(value) > MAX_DESTINATION_VALUE_LENGTH:
            return None
    return dict(destination)
