from pathlib import Path

import pytest

from imbue.chat.harnesses.codex.account_binding import read_codex_account_base_url


@pytest.mark.parametrize(
    ("config_text", "expected"),
    [
        (
            'cli_auth_credentials_store = "file"\nopenai_base_url = "http://127.0.0.1:4000/v1"\n',
            "http://127.0.0.1:4000/v1",
        ),
        ('cli_auth_credentials_store = "file"\n', None),
        ("openai_base_url = \n", None),
        (None, None),
    ],
)
def test_an_accounts_endpoint_is_the_one_its_codex_config_names(
    tmp_path: Path, config_text: str | None, expected: str | None
) -> None:
    if config_text is not None:
        (tmp_path / "config.toml").write_text(config_text)

    assert read_codex_account_base_url(tmp_path) == expected
