"""What the chat app tells an agent it moved to another account, and the workers that move leaves behind.

A rebind restarts the agent on the new account with nothing else to tell it, so the rebind delivers
``account_switch_note`` first; a handoff's successor learns the same through its prompt, which carries
``workers_left_behind_section``. Either names the workers the chat launched that still run on the account
it left, with the command that moves each one.
"""

from collections.abc import Sequence
from typing import Final

from imbue.chat.harnesses.message_display import ACCOUNT_SWITCH_NOTE_TAG
from imbue.imbue_common.pure import pure

# The launch-task skill's command that moves one of a chat's workers to the chat's own account.
WORKER_SWITCH_COMMAND: Final[str] = (
    "uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py switch-account --name <name>"
)


@pure
def workers_left_behind_section(previous_account_label: str, worker_names: Sequence[str]) -> str:
    """A paragraph naming the workers still on the account the chat left, ending in a blank line; '' for none."""
    if not worker_names:
        return ""
    names = ", ".join(worker_names)
    return (
        f"Background agents this chat launched still run on {previous_account_label}: {names}. "
        f"Move each one to this chat's account with `{WORKER_SWITCH_COMMAND}`, so it keeps working "
        "if that account stops answering.\n\n"
    )


@pure
def account_switch_note(previous_account_label: str, target_account_label: str, worker_names: Sequence[str]) -> str:
    """The note a rebound agent receives before anything else: where it runs now, and what that leaves to do."""
    return (
        f"<{ACCOUNT_SWITCH_NOTE_TAG}>\n"
        f"<summary>Moved from {previous_account_label} to {target_account_label}</summary>\n"
        f"The Imbue Studio app moved this chat from {previous_account_label} to {target_account_label} and "
        "restarted you on it. Your conversation carried over. If your work stopped, because this move interrupted "
        "it or because the previous account reached a usage limit or stopped answering, carry on with it now.\n\n"
        f"{workers_left_behind_section(previous_account_label, worker_names)}"
        "If nothing was interrupted and nothing above asks anything of you, reply in one short line that this chat "
        f"now runs on {target_account_label}, and end your turn.\n"
        f"</{ACCOUNT_SWITCH_NOTE_TAG}>"
    )
