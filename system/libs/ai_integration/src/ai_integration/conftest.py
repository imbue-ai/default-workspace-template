import os
import re
import shutil
from pathlib import Path
from typing import Final

import pytest

# pi-ai's code, under the directory pi's packages are installed in
_PI_AI_CODE: Final = Path("node_modules", "@earendil-works", "pi-ai", "dist")
# pi's own extensions, under its package
_PI_EXTENSIONS_CODE: Final = Path("dist", "extensions")
_QUOTED_UPPER_CASE_NAME: Final = re.compile(r'"([A-Z][A-Z0-9_]*)"')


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
def installed_pi_variable_names() -> frozenset[str]:
    """Every upper-case name quoted in the pi-ai and extensions code of the ``pi`` on PATH; the test skips where there is none."""
    executable = shutil.which("pi")
    if executable is None:
        pytest.skip("pi not on PATH")
    install_dirs = Path(executable).resolve().parents
    pi_ai_code = next(
        (d / _PI_AI_CODE for d in install_dirs if (d / _PI_AI_CODE).is_dir()), None
    )
    extensions_code = next(
        (
            d / _PI_EXTENSIONS_CODE
            for d in install_dirs
            if (d / _PI_EXTENSIONS_CODE).is_dir()
        ),
        None,
    )
    if pi_ai_code is None or extensions_code is None:
        pytest.skip("the pi on PATH has no pi-ai or extensions code")
    sources = [*pi_ai_code.rglob("*.js"), *extensions_code.rglob("*.js")]
    return frozenset(
        name
        for source in sources
        for name in _QUOTED_UPPER_CASE_NAME.findall(source.read_text(encoding="utf-8"))
    )
