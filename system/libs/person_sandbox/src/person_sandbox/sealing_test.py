import base64
import json
import os
import stat
import threading
from pathlib import Path

import pytest

from person_sandbox import sealing
from person_sandbox.errors import InvalidNameError
from person_sandbox.errors import MasterKeyError
from person_sandbox.errors import SealError

MASTER = bytes(range(32))
A = "u-aaaaaaaaaaaaaaaaaaaaaaaa"
B = "u-bbbbbbbbbbbbbbbbbbbbbbbb"


def test_the_master_key_is_made_once_with_mode_0600(tmp_path: Path) -> None:
    key = sealing.load_or_create_master_key(tmp_path / "app")
    path = tmp_path / "app" / sealing.KEY_FILE_NAME
    assert len(key) == sealing.KEY_BYTES
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert sealing.load_or_create_master_key(tmp_path / "app") == key
    assert [p.name for p in (tmp_path / "app").iterdir()] == [sealing.KEY_FILE_NAME]


def test_processes_starting_together_agree_on_one_key(tmp_path: Path) -> None:
    keys: list[bytes] = []
    threads = [
        threading.Thread(target=lambda: keys.append(sealing.load_or_create_master_key(tmp_path))) for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(keys)) == 1


def test_a_loose_key_file_is_tightened_and_a_short_one_refused(tmp_path: Path) -> None:
    path = tmp_path / sealing.KEY_FILE_NAME
    path.write_bytes(os.urandom(32))
    path.chmod(0o644)
    sealing.load_or_create_master_key(tmp_path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.write_bytes(b"short")
    with pytest.raises(MasterKeyError):
        sealing.load_or_create_master_key(tmp_path)


def test_a_record_opens_only_for_its_app_and_its_person() -> None:
    sealed = sealing.seal(MASTER, "app one v1", A, b"secret")
    assert b"secret" not in sealed
    assert sealing.open_sealed(MASTER, "app one v1", A, sealed) == b"secret"
    with pytest.raises(SealError):
        sealing.open_sealed(MASTER, "app one v1", B, sealed)
    with pytest.raises(SealError):
        sealing.open_sealed(MASTER, "app two v1", A, sealed)
    with pytest.raises(SealError):
        sealing.open_sealed(bytes(32), "app one v1", A, sealed)


def test_a_damaged_or_unknown_record_is_refused() -> None:
    record = json.loads(sealing.seal(MASTER, "app v1", A, b"secret"))
    data = bytearray(base64.b64decode(record["data"]))
    data[0] ^= 1
    for bad in (
        b"not json",
        b"[]",
        json.dumps({**record, "v": 2}).encode(),
        json.dumps({**record, "data": base64.b64encode(bytes(data)).decode()}).encode(),
        json.dumps({"v": 1}).encode(),
    ):
        with pytest.raises(SealError):
            sealing.open_sealed(MASTER, "app v1", A, bad)


def test_sealed_text_round_trips_and_plain_text_is_refused() -> None:
    stored = sealing.seal_text(MASTER, "app v1", A, "héllo")
    assert sealing.is_sealed_text(stored)
    assert sealing.open_text(MASTER, "app v1", A, stored) == "héllo"
    with pytest.raises(SealError):
        sealing.open_text(MASTER, "app v1", B, stored)
    with pytest.raises(SealError):
        sealing.open_text(MASTER, "app v1", A, "héllo")
    with pytest.raises(SealError):
        sealing.open_text(MASTER, "app v1", A, "enc1:AAAA")


@pytest.mark.parametrize("label", ["", "a:b", "line\nbreak"])
def test_an_unusable_app_label_is_refused(label: str) -> None:
    with pytest.raises(InvalidNameError):
        sealing.derive_person_key(MASTER, label, A)
