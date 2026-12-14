import pytest
from workspace_layout.primitives import WindowId

from imbue.app_sdk.identity import RequestIdentity
from imbue.system_interface.shell.clients import client_id_of_browser
from imbue.system_interface.shell.errors import InvalidShellValueError
from imbue.system_interface.shell.primitives import BrowserId
from imbue.system_interface.shell.primitives import mint_window_id


def test_minted_window_ids_are_distinct_and_in_the_fixed_shape() -> None:
    minted = mint_window_id()
    assert WindowId(str(minted)) == minted
    assert minted != mint_window_id()


def test_a_client_id_the_shell_derived_is_no_browser_id() -> None:
    """Any id a browser mints for itself is a browser id; the id the shell derives for a visitor's client of it is
    refused as one, so nobody can arrive as the browser a derived id would name."""
    alice = RequestIdentity(owner=False, user_id="user-alice", email="alice@example.com")
    for minted in ("0b1f6f0e-52b0-4d0e-9a55-0f6f2f1f3c11", "client-mb3k2x-9f8e7d", "c-laptop"):
        assert BrowserId(minted) == minted
    derived = client_id_of_browser(BrowserId("0b1f6f0e-52b0-4d0e-9a55-0f6f2f1f3c11"), alice)

    with pytest.raises(InvalidShellValueError):
        BrowserId(str(derived))
