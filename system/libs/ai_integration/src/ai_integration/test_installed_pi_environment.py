import os
import subprocess
from pathlib import Path

from ai_integration.pi_exec import pi_environment


def test_the_installed_pi_finds_no_model_from_any_variable_its_code_names_in_a_call_environment(
    installed_pi_variable_names: frozenset[str], tmp_path: Path
) -> None:
    account_dir = tmp_path / "account"
    account_dir.mkdir()
    ambient_environment = {
        **dict.fromkeys(installed_pi_variable_names, "ambient"),
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "PI_OFFLINE": "1",
    }

    listing = subprocess.run(
        ["pi", "--list-models"],
        env=pi_environment(account_dir, ambient_environment),
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )

    assert installed_pi_variable_names
    assert listing.returncode == 0, listing.stderr
    assert "No models available" in listing.stdout, (
        f"pi lists models of {sorted({row.split()[0] for row in listing.stdout.splitlines()[1:] if row.strip()})}"
    )
