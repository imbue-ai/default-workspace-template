from pathlib import Path

from inline_snapshot import snapshot

from imbue.imbue_common.ratchet_testing import standard_ratchet_checks as rc
from imbue.imbue_common.ratchet_testing.ratchets import check_no_type_errors
from imbue.imbue_common.ratchet_testing.standard_ratchet_checks import RegexRatchetRule
from imbue.imbue_common.ratchet_testing.standard_ratchet_checks import assert_ratchet

_DIR = Path(__file__).parent


# --- Code safety ---


def test_prevent_todos() -> None:
    rc.check_todos(_DIR, snapshot(0))


def test_prevent_exec_usage() -> None:
    rc.check_exec(_DIR, snapshot(0))


def test_prevent_eval_usage() -> None:
    rc.check_eval(_DIR, snapshot(0))


def test_prevent_while_true() -> None:
    rc.check_while_true(_DIR, snapshot(0))


def test_prevent_time_sleep() -> None:
    rc.check_time_sleep(_DIR, snapshot(0))


def test_prevent_global_keyword() -> None:
    rc.check_global_keyword(_DIR, snapshot(0))


def test_prevent_bare_print() -> None:
    rc.check_bare_print(_DIR, snapshot(0))


# --- Exception handling ---


def test_prevent_bare_except() -> None:
    rc.check_bare_except(_DIR, snapshot(0))


def test_prevent_broad_exception_catch() -> None:
    rc.check_broad_exception_catch(_DIR, snapshot(2))


def test_prevent_builtin_exception_raises() -> None:
    rc.check_builtin_exception_raises(_DIR, snapshot(0))


# --- Import style ---


def test_prevent_inline_imports() -> None:
    rc.check_inline_imports(_DIR, snapshot(0))


def test_prevent_relative_imports() -> None:
    rc.check_relative_imports(_DIR, snapshot(0))


# --- Banned libraries and patterns ---


def test_prevent_asyncio_import() -> None:
    rc.check_asyncio_import(_DIR, snapshot(0))


def test_prevent_dataclasses_import() -> None:
    rc.check_dataclasses_import(_DIR, snapshot(0))


# --- The share token and permission requests stay out ---

_PREVENT_SHARE_TOKEN_AND_PERMISSION_LEDGER = RegexRatchetRule(
    rule_name="The share token or the permission-request ledger",
    rule_description=(
        "The outbox delivers to the workspace's inbox app, which needs no credential and holds no permission "
        "requests, so the service reads no share.env and keeps no permission_requests.json"
    ),
    pattern_string=r"share\.env|ShareMaterials|permission_requests\.json",
)


def test_prevent_share_token_and_permission_ledger() -> None:
    assert_ratchet(
        _PREVENT_SHARE_TOKEN_AND_PERMISSION_LEDGER,
        _DIR,
        snapshot(0),
        excluded_patterns=("test_notification_outbox_ratchets.py",),
    )


def test_no_type_errors() -> None:
    check_no_type_errors(_DIR)
