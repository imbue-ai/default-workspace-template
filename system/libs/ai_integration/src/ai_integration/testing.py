import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from ai_integration.account_index import INDEX_VERSION
from ai_integration.agy_exec import (
    AGY_GEMINI_API_KEY_FILENAME,
    AGY_GEMINI_BASE_URL_FILENAME,
)
from ai_integration.grok_exec import GROK_AUTH_FILENAME, GROK_CONFIG_FILENAME

_ROW: Final[Mapping[str, object]] = {
    "id": "a1",
    "lane": "anthropic",
    "seq": 1,
    "display": "Anthropic",
}


def _without(row: Mapping[str, object], key: str) -> dict[str, object]:
    return {name: value for name, value in row.items() if name != key}


def _index_bytes(*accounts: Mapping[str, object], **fields: object) -> bytes:
    """A current-version index of ``accounts``, with ``fields`` replacing or adding top-level fields."""
    return json.dumps(
        {"version": INDEX_VERSION, "accounts": list(accounts), **fields}
    ).encode()


# The index each of UNREADABLE_INDEX_CONTENTS but the first four is one change from.
WELL_FORMED_INDEX_CONTENTS: Final = _index_bytes(_ROW)

# Account index files the reader refuses, by what is wrong with each.
UNREADABLE_INDEX_CONTENTS: Final[Mapping[str, bytes]] = {
    "malformed-json": b"{ not json",
    "not-utf8": b'{"version": 2, "accounts": [\xff\xfe]}',
    "not-an-object": b"[]",
    "too-deeply-nested": b"[" * 100_000 + b"]" * 100_000,
    "null-version": _index_bytes(version=None),
    "string-version": _index_bytes(version=str(INDEX_VERSION)),
    "boolean-version": _index_bytes(version=True),
    "newer-version": _index_bytes(_ROW, version=INDEX_VERSION + 1),
    "unknown-field": _index_bytes(_ROW, pinned=None),
    "unknown-account-field": _index_bytes({**_ROW, "colour": "blue"}),
    "account-without-seq": _index_bytes(_without(_ROW, "seq")),
    "account-without-display": _index_bytes(_without(_ROW, "display")),
}


def write_ai_accounts(
    root: Path,
    rows: Sequence[tuple[str, str, str]],
    *,
    mru: str | None = None,
    default_account: str | None = None,
) -> Path:
    """Write a version-2 account index of ``(id, lane, display)`` rows, in index order, and a folder per row."""
    root.mkdir(parents=True, exist_ok=True)
    for account_id, _, _ in rows:
        (root / account_id).mkdir()
    index = {
        "version": 2,
        "accounts": [
            {"id": account_id, "lane": lane, "seq": seq, "display": display, "name": ""}
            for seq, (account_id, lane, display) in enumerate(rows, start=1)
        ],
        "mru": mru,
        "default_account": default_account,
    }
    (root / "index.json").write_text(json.dumps(index))
    return root


def write_stub_executable(bin_dir: Path, name: str, python_source: str) -> Path:
    """Write an executable Python script called ``name`` into ``bin_dir``."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    path = bin_dir / name
    path.write_text("#!/usr/bin/env python3\n" + python_source)
    path.chmod(0o755)
    return path


def write_pi_key(account_dir: Path, provider_id: str) -> Path:
    """Write a pi ``auth.json`` holding a placeholder key for ``provider_id``, as the chat's sign-in writes it."""
    path = account_dir / "auth.json"
    path.write_text(
        json.dumps({provider_id: {"type": "api_key", "key": f"fake-{provider_id}-key"}})
    )
    path.chmod(0o600)
    return path


def write_agy_sign_in(account_dir: Path) -> Path:
    """Write a placeholder Antigravity sign-in token into the account folder ``account_dir``."""
    path = account_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("placeholder-token")
    return path


def write_agy_gemini_api_key(account_dir: Path, api_key: str) -> Path:
    """Write ``api_key`` as the Gemini API key of the account folder ``account_dir``, as the chat's sign-in writes it."""
    path = account_dir / AGY_GEMINI_API_KEY_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{api_key}\n")
    path.chmod(0o600)
    return path


def write_agy_gemini_base_url(account_dir: Path, base_url: str) -> Path:
    """Write ``base_url`` as the endpoint the Gemini API key of the account folder ``account_dir`` goes to, as the chat's sign-in writes it."""
    path = account_dir / AGY_GEMINI_BASE_URL_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{base_url}\n")
    path.chmod(0o600)
    return path


def write_grok_sign_in(account_dir: Path) -> Path:
    """Write a placeholder grok sign-in, and the ``config.toml`` the chat seeds beside it, into the account folder ``account_dir``."""
    account_dir.mkdir(parents=True, exist_ok=True)
    (account_dir / GROK_CONFIG_FILENAME).write_text("[cli]\nauto_update = false\n")
    path = account_dir / GROK_AUTH_FILENAME
    path.write_text(json.dumps({"cursor::session": {"key": "placeholder-token"}}))
    path.chmod(0o600)
    return path
