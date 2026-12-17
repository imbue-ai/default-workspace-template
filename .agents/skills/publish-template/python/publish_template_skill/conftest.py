import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from publish_template_skill.latchkey_testing import FakeLatchkey, install_fake_latchkey


@pytest.fixture(autouse=True, scope="module")
def _isolate_git_config() -> Iterator[None]:
    """Keep the global and system git config out of every git command the tests run.

    A workspace with GitHub sync on sets a global ``core.hooksPath``, which makes
    git skip the hooks a test installs in its own repo (a refusing
    ``pre-commit``, say), and a developer's global ``commit.gpgsign`` would reach
    every commit the scripts make. The helpers set each repo's identity, so
    nothing here needs the global file. Module-scoped so the repos a module's
    shared fixtures build are covered too.
    """
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        yield


@pytest.fixture
def fake_latchkey(tmp_path: Path) -> FakeLatchkey:
    return install_fake_latchkey(tmp_path)
