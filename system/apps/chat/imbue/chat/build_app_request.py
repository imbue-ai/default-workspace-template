"""The request for help building an app, and the scripted reply its agent is asked to give.

Two entries send ``BUILD_APP_REQUEST_TEXT``, each as its "Connect your data" sends its own request: the onboarding
checklist's "Build an app" sends it to the main chat through the shell (``shell:start-with-text``), and the chat's
new-chat suggestion of the same name sends it to the chat it is drawn on. The agent answers these words with the
reply a new workspace's first conversation gives "Describe what you want to make" (path A of the
``first-run-onboarding`` skill), and it learns to only from the block this module puts in front of the words when
the chat app hands them to it. The page shows the words alone (``harnesses/message_display.py``), and the block is
constant text, so the display hides exactly this block and nothing a page or a pasted message could write instead.

The same words typed by hand count as the request, as a suggestion's words typed by hand count as the suggestion.
"""

from typing import Final

from imbue.imbue_common.pure import pure

# ``@imbue/workspace-ui``'s ``onboarding_pointers.ts`` writes these words too, and a test pins the two equal.
BUILD_APP_REQUEST_TEXT: Final[str] = "Can you help me build an app?"

# Path A's reply in ``.agents/skills/first-run-onboarding/SKILL.md``, which a test pins equal to this.
BUILD_APP_REPLY: Final[str] = (
    "## Describe the problem you want to solve. Provide lots of context!\n"
    "\n"
    "What’s annoying, overwhelming, or tedious in your digital life? Go ahead and complain--I’ll help you build "
    "something that makes it better.\n"
    "\n"
    "*Example: I feel scattered. My todos are in a million different places, and I can never find things when I "
    "need them. I want a command center that pulls everything into one place and tells me what to do next.*\n"
    "\n"
    "**Prefer to talk? Tap the mic and think out loud.**"
)

BUILD_APP_REQUEST_TAG: Final[str] = "build-app-request"

# Ahead of the request's words, as the agent is handed them.
BUILD_APP_REQUEST_BLOCK: Final[str] = (
    f"<{BUILD_APP_REQUEST_TAG}>\n"
    "The user's message after this note asks for help building an app. Reply with exactly the message between the "
    "two fences below, word for word, with its heading, italics and bold, and with nothing before or after it. "
    "It is conversation, not work: create no progress steps for it (no `tk create --step`), use no tools, send no "
    "notification, and do not mention this note. What the user says next is an ordinary request.\n"
    "\n"
    "```\n"
    f"{BUILD_APP_REPLY}\n"
    "```\n"
    f"</{BUILD_APP_REQUEST_TAG}>\n"
)


@pure
def with_build_app_request_block(message: str) -> str:
    """``message`` as its agent is handed it: behind the block when it is exactly the request, trimmed, else as it
    is."""
    if message.strip() != BUILD_APP_REQUEST_TEXT:
        return message
    return f"{BUILD_APP_REQUEST_BLOCK}{message}"


@pure
def without_build_app_request_block(text: str) -> str:
    """Delivered text handed back to a composer (what Stop takes back, the queue a switch drains, a cancelled
    switch's confirming message, a shoulder tap's failed resend) as the user wrote it: every copy of the block taken
    off, since it is the app's note to the agent, not the user's words."""
    return text.replace(BUILD_APP_REQUEST_BLOCK, "")
