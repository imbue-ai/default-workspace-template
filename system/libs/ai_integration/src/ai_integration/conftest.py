import os
import re
import shutil
from pathlib import Path
from typing import Final

import pytest

# pi-ai's table of provider credential variables, under the directory pi's packages are installed in
_PI_CREDENTIAL_TABLE: Final = Path(
    "node_modules", "@earendil-works", "pi-ai", "dist", "env-api-keys.js"
)
_QUOTED_VARIABLE_NAME: Final = re.compile(r'"([A-Z][A-Z0-9_]*)"')


@pytest.fixture(autouse=True)
def isolated_accounts_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Points the accounts root at an empty folder, so no test reads the real accounts in the passwd home."""
    root = tmp_path / "no-accounts"
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
    return root


@pytest.fixture
def anthropic_snapshot_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A key snapshot path under ``tmp_path``, with every process-env Anthropic credential cleared."""
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return str(tmp_path / "data" / ".secrets" / "anthropic.env")


@pytest.fixture
def stub_bin_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A directory put first on ``PATH``, for stub CLI executables."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    return bin_dir


@pytest.fixture
def installed_pi_credential_variables() -> frozenset[str]:
    """Every variable the credential table of the ``pi`` on PATH names; the test skips where there is none."""
    executable = shutil.which("pi")
    if executable is None:
        pytest.skip("pi not on PATH")
    for directory in Path(executable).resolve().parents:
        table = directory / _PI_CREDENTIAL_TABLE
        if table.is_file():
            return frozenset(_QUOTED_VARIABLE_NAME.findall(table.read_text()))
    pytest.skip("the pi on PATH has no credential table")
