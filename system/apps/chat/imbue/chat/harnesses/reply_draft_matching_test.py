from imbue.chat.harnesses.reply_draft_matching import is_landed_reply
from imbue.chat.harnesses.reply_draft_matching import is_landed_terminal_reply


def test_is_landed_reply_ignores_the_markdown_the_reverse_mapping_cannot_restore() -> None:
    landed = ["## Steps\n\n```python\nprint('hi')\n```\n\n1. First"]

    assert is_landed_reply("**Steps**\n\n```\nprint('hi')\n```", landed)
    assert not is_landed_reply("A different reply entirely.", landed)
    assert is_landed_reply("   ", landed)


def test_a_terminal_draft_is_landed_through_what_the_terminal_changed_in_the_reply() -> None:
    landed = [
        "The template is now public: https://github.com/example/app\n\nThe page loads.",
        "1. Open the chat.\n1. Scroll down.\n1. Check the photos.",
        "| Option | Effect |\n| --- | --- |\n| Anchor | Reads only what the turn drew below the message |",
    ]

    url_drawn_as_a_link = (
        "The template is now public: [https://github.com/example/app](https://github.com/example/app)"
    )
    list_renumbered = "1. Open the chat.\n2. Scroll down.\n3. Check the photos."
    wrapped_cells_interleaved = (
        "| Option | Effect |\n| --- | --- |\n| Anchor | Reads only what the turn |\n|  | drew below the message |"
    )
    assert is_landed_terminal_reply(url_drawn_as_a_link, landed)
    assert is_landed_terminal_reply(list_renumbered, landed)
    assert is_landed_terminal_reply(wrapped_cells_interleaved, landed)
    assert is_landed_terminal_reply("", landed)


def test_a_terminal_draft_that_says_something_new_is_not_landed() -> None:
    landed = ["The final checks are still running. I'll report back when they finish."]

    assert not is_landed_terminal_reply("The final checks passed, and the fix is live", landed)
    assert not is_landed_terminal_reply("A different reply entirely.", landed)
