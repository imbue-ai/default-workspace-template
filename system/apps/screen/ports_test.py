from pathlib import Path

from app_manifest.manifest import ManifestReadMode
from app_manifest.manifest import load_manifest
from screen.primitives import CDP_PROXY_PORT
from screen.primitives import NEKO_PORT


def test_the_manifest_declares_the_ports_the_stack_binds_beside_the_services_own() -> None:
    manifest = load_manifest(Path(__file__).resolve().parent / "app.toml", mode=ManifestReadMode.STRICT)

    assert {port.name: port.number for port in manifest.ports} == {"cdp-proxy": CDP_PROXY_PORT, "neko": NEKO_PORT}
