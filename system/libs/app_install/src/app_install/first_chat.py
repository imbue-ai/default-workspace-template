"""What an install at the end of a workspace's creation leaves for the workspace's first chat.

A workspace can be created with an app: the last step of the creation runs ``app-install install`` there, before
any agent or person is in the workspace. What needs a person (permissions, secrets, adaptation) is the
``install-app`` skill's job, so the installer hands the app over to the workspace's first chat itself
(``--hand-over-to-first-chat``): one assistant turn saying what the install came to, and ``/install-app <url>`` as
the message the chat sends as the user's own when its first agent launches. The skill finds the app already
installed and carries on from there, and an install that fell short is how it is tried again, so the message is
handed over whatever the install came to.
"""

from collections.abc import Mapping
from enum import auto
from typing import Final
from typing import assert_never

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from pydantic import Field

# The workspace skill that sets an installed app up with the user, named by the slash command that invokes it.
INSTALL_APP_SKILL_NAME: Final[str] = "install-app"
# The installer's own words ride the turn so they outlive the creation's progress page; bounded to stay a turn.
_DETAIL_MAX_CHARS: Final[int] = 1000


class InstallResult(LowerCaseStrEnum):
    """What a run of ``install`` came to, as its result line names it."""

    INSTALLED = auto()
    COLLISION = auto()
    NOT_AN_APP = auto()
    NEEDS_GITHUB_ACCESS = auto()
    UNREACHABLE = auto()
    REFUSED = auto()


class InstallHandover(FrozenModel):
    """What an install leaves for the workspace's first chat."""

    turn_text: str = Field(description="The assistant turn that says what the install came to, as markdown")
    first_message: str = Field(description="The message that hands the app to the workspace's install skill")


@pure
def _installer_words(fields: Mapping[str, object]) -> str:
    """What a result line says beyond its result: its ``detail``, else the ``problems`` it lists."""
    detail = fields.get("detail")
    if isinstance(detail, str) and detail:
        return detail[:_DETAIL_MAX_CHARS]
    problems = fields.get("problems")
    if isinstance(problems, list):
        return "; ".join(str(problem) for problem in problems)[:_DETAIL_MAX_CHARS]
    return ""


@pure
def _turn_text(result: InstallResult, fields: Mapping[str, object]) -> str:
    match result:
        case InstallResult.INSTALLED:
            name = fields.get("name")
            return (
                f"**{name if isinstance(name, str) and name else 'The app'}** is installed in this workspace. "
                "Setting it up continues here once you sign in."
            )
        case InstallResult.COLLISION:
            shortfall = "The app wasn't installed: something in the workspace already uses a name it needs."
        case InstallResult.NOT_AN_APP:
            shortfall = "The app wasn't installed: that address doesn't hold an app."
        case InstallResult.NEEDS_GITHUB_ACCESS:
            shortfall = "The app isn't installed yet: the workspace needs permission to read it from GitHub."
        case InstallResult.UNREACHABLE:
            shortfall = "The app wasn't installed: the workspace couldn't reach it."
        case InstallResult.REFUSED:
            shortfall = "The app wasn't installed."
        case _ as unreachable:
            assert_never(unreachable)
    words = _installer_words(fields)
    said = f" ({words})" if words else ""
    return f"{shortfall}{said} Installing it continues here once you sign in."


@pure
def build_install_handover(url: str, result: InstallResult, fields: Mapping[str, object]) -> InstallHandover:
    """What the install of ``url`` leaves for the first chat, given its result and its result line's ``fields``."""
    return InstallHandover(turn_text=_turn_text(result, fields), first_message=f"/{INSTALL_APP_SKILL_NAME} {url}")
