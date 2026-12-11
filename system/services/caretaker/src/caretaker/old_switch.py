"""Turning the Caretaker's routine back on where the user switched it off while it was the old weekly check-up.

Before minds-v0.11.5 the routine was a beta weekly check that shipped off, and the switch a user flipped then is
kept in the routine's state, where it outranks the definition's new default. A switch that is off while the
Caretaker has no state of its own was flipped before the nightly check ever ran (its first run writes that state),
so it is put back to the definition's default; an off from the nightly Caretaker's time, a no included, is kept.
The pass runs once per workspace: a workspace that passed it never has its switch touched again.

CLEANUP: remove this module, its ``reset-old-switch`` command and the bootstrap's call to it once every workspace
has booted a release with it.
"""

from typing import Final

from caretaker.state import CaretakerStateStore
from imbue.imbue_common.model_update import to_update
from routines.data_types import RoutineState
from routines.interfaces import StateStoreInterface
from routines.primitives import RoutineId

OLD_SWITCH_PASS_MARKER_FILENAME: Final[str] = "old_switch_reset_done"


def _without_off_switch(state: RoutineState) -> RoutineState:
    if state.is_enabled is not False:
        return state
    return state.model_copy_update(to_update(state.field_ref().is_enabled, None))


def reset_old_weekly_switch(store: CaretakerStateStore, states: StateStoreInterface, routine_id: RoutineId) -> bool:
    """Put an off switch from the weekly check-up's time back to the definition's default, once per workspace;
    answers whether it did."""
    marker = store.directory / OLD_SWITCH_PASS_MARKER_FILENAME
    if marker.exists():
        return False
    is_reset = not store.state_path.exists() and states.read(routine_id).is_enabled is False
    if is_reset:
        states.update(routine_id, _without_off_switch)
    store.directory.mkdir(parents=True, exist_ok=True)
    marker.touch()
    return is_reset
