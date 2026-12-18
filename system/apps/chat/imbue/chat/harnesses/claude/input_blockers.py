"""What a send Claude refused tells the person, for each thing mngr names as holding Claude's input."""

from typing import assert_never

from imbue.mngr_claude.dialogs import ClaudeInputBlocker


def claude_input_blocked_sentence(blocked_by: str) -> str | None:
    """The sentence for a send refused because ``blocked_by`` holds Claude's input.

    None for a blocker with nothing more specific to say, which keeps the generic sentence. The chat app runs the
    mngr it pins, so a name that is not a ``ClaudeInputBlocker`` is a bug and raises.
    """
    match ClaudeInputBlocker(blocked_by):
        case ClaudeInputBlocker.UNRECOGNIZED:
            return None
        case ClaudeInputBlocker.PERMISSION_REQUEST:
            return "The agent is waiting for you to answer a permission request in its terminal."
        case ClaudeInputBlocker.MODEL_SWITCH_WARNING:
            return "The agent is waiting for you to confirm a model switch in its terminal."
        case ClaudeInputBlocker.EFFORT_SWITCH_WARNING:
            return "The agent is waiting for you to confirm an effort level change in its terminal."
        case ClaudeInputBlocker.USAGE_LIMIT_REACHED:
            return "The agent has hit its usage limit and is asking in its terminal what to do next."
        case ClaudeInputBlocker.LSP_PLUGIN_INSTALL | ClaudeInputBlocker.PLUGIN_INSTALL:
            return "The agent is asking in its terminal whether to install a plugin."
        case ClaudeInputBlocker.BYPASS_PERMISSIONS_WARNING:
            return "The agent is waiting for you to accept Bypass Permissions mode in its terminal."
        case ClaudeInputBlocker.SUBAGENT_CONVERSATION_IN_VIEW:
            return (
                "The agent's terminal is showing a subagent's conversation, so your message would go to that "
                'subagent. Switch back to the main conversation there: select "main" under its input box and press '
                "Enter."
            )
        case ClaudeInputBlocker.PENDING_SHELL_COMMAND:
            return "The agent's terminal has an unsent shell command. Press Enter there to run it, or Escape to cancel it."
        case _ as unreachable:
            assert_never(unreachable)
