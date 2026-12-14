from imbue.chat.harnesses.reply_draft_matching import is_landed_reply


def test_is_landed_reply_ignores_the_markdown_the_reverse_mapping_cannot_restore() -> None:
    landed = ["## Steps\n\n```python\nprint('hi')\n```\n\n1. First"]

    assert is_landed_reply("**Steps**\n\n```\nprint('hi')\n```", landed)
    assert not is_landed_reply("A different reply entirely.", landed)
    assert is_landed_reply("   ", landed)


def test_is_landed_reply_ignores_the_numbers_a_terminal_counts_a_list_up_with() -> None:
    landed = ["1. Open the chat.\n1. Scroll down.\n1. Check the photos."]

    assert is_landed_reply("1. Open the chat.\n2. Scroll down.\n3. Check the photos.", landed)
    assert not is_landed_reply("1. Open the chat.\n2. Scroll up.\n3. Check the photos.", landed)
