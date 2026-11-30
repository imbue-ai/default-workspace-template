import pytest

from app_install.first_chat import InstallHandover
from app_install.first_chat import InstallResult
from app_install.first_chat import build_install_handover

_URL = "https://github.com/example/pantry"
_CONTINUES = "Installing it continues here once you sign in."


def test_an_installed_app_is_handed_over_by_name_with_the_command_that_sets_it_up() -> None:
    handover = build_install_handover(_URL, InstallResult.INSTALLED, {"name": "pantry", "problems": ["no programs"]})

    assert handover == InstallHandover(
        turn_text="**pantry** is installed in this workspace. Setting it up continues here once you sign in.",
        first_message="/install-app https://github.com/example/pantry",
    )


@pytest.mark.parametrize(
    ("result", "fields", "turn_text"),
    [
        (
            InstallResult.COLLISION,
            {"url": _URL, "problems": ["the skill weekly-review is taken", "port 8081 is taken"]},
            "The app wasn't installed: something in the workspace already uses a name it needs. "
            f"(the skill weekly-review is taken; port 8081 is taken) {_CONTINUES}",
        ),
        (
            InstallResult.NOT_AN_APP,
            {"url": _URL, "detail": "it has no app.toml at its root"},
            f"The app wasn't installed: that address doesn't hold an app. (it has no app.toml at its root) {_CONTINUES}",
        ),
        (
            InstallResult.NEEDS_GITHUB_ACCESS,
            {"url": _URL, "detail": "the repository could not be read"},
            "The app isn't installed yet: the workspace needs permission to read it from GitHub. "
            f"(the repository could not be read) {_CONTINUES}",
        ),
        (
            InstallResult.UNREACHABLE,
            {"url": _URL, "detail": ""},
            f"The app wasn't installed: the workspace couldn't reach it. {_CONTINUES}",
        ),
        (
            InstallResult.REFUSED,
            {"url": _URL, "detail": "git-subtree is not installed"},
            f"The app wasn't installed. (git-subtree is not installed) {_CONTINUES}",
        ),
    ],
)
def test_an_install_that_fell_short_is_handed_over_with_the_installers_words_to_be_tried_again(
    result: InstallResult, fields: dict[str, object], turn_text: str
) -> None:
    handover = build_install_handover(_URL, result, fields)

    assert handover == InstallHandover(turn_text=turn_text, first_message=f"/install-app {_URL}")


def test_an_installed_app_with_no_name_and_words_too_long_for_a_turn_are_still_handed_over() -> None:
    unnamed = build_install_handover(_URL, InstallResult.INSTALLED, {})
    long_winded = build_install_handover(_URL, InstallResult.REFUSED, {"detail": "x" * 5000})

    assert unnamed.turn_text.startswith("**The app** is installed in this workspace.")
    assert long_winded.turn_text == f"The app wasn't installed. ({'x' * 1000}) {_CONTINUES}"
