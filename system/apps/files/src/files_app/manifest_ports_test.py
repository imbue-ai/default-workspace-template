from pathlib import Path

from app_manifest.manifest import ManifestReadMode
from app_manifest.manifest import load_manifest
from files_app.main import APP_PORT


def test_the_manifest_declares_the_port_the_files_server_listens_on() -> None:
    manifest = load_manifest(Path(__file__).resolve().parents[2] / "app.toml", mode=ManifestReadMode.STRICT)

    assert {port.name: port.number for port in manifest.ports} == {"server": APP_PORT}
