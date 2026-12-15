from pathlib import Path

from imbue.system_interface.shell.onboarding_facts import ONBOARDING_FACTS_FILENAME
from imbue.system_interface.shell.onboarding_facts import OnboardingFacts
from imbue.system_interface.shell.onboarding_facts import OnboardingFactsStore
from imbue.system_interface.shell.onboarding_facts import OwnerArrival


def test_no_fact_is_written_until_the_record_says_so_and_what_is_stored_is_read_back(tmp_path: Path) -> None:
    store = OnboardingFactsStore(state_directory=tmp_path / "state")
    assert store.read() == OnboardingFacts(done_item_ids=(), built_app_names=(), owner_arrival=OwnerArrival.UNDECIDED)

    written = OnboardingFacts(
        done_item_ids=("tour", "new_chat"), built_app_names=("todo-list",), owner_arrival=OwnerArrival.WRITTEN
    )
    store.write(written)

    assert OnboardingFactsStore(state_directory=tmp_path / "state").read() == written


def test_a_record_that_cannot_be_used_reads_as_nothing_written(tmp_path: Path) -> None:
    store = OnboardingFactsStore(state_directory=tmp_path)
    for unusable in ("not json", '{"version": 2, "done_item_ids": ["tour"]}', '{"version": 1, "done_item_ids": 3}'):
        (tmp_path / ONBOARDING_FACTS_FILENAME).write_text(unusable)

        assert store.read() == OnboardingFacts()
