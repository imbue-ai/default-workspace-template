"""_download.sh against an upstream outage, in real time: the outage's length is what is under test."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from bootstrap.testing import run_sourced

_DOWNLOAD = Path(__file__).with_name("_download.sh")


@pytest.mark.timeout(90)
def test_a_download_rides_out_an_upstream_that_answers_500_for_twelve_seconds(
    flaky_artifact_server: Any, tmp_path: Path
) -> None:
    flaky_artifact_server.fail_for_seconds = 12.0
    dest = tmp_path / "artifact"

    result = run_sourced(
        _DOWNLOAD,
        f'download "{flaky_artifact_server.url}" "{dest}"',
        extra_env={},
    )

    assert result.returncode == 0, result.stderr
    assert dest.read_bytes() == flaky_artifact_server.body
