"""What the data copy takes from the routines library: where a routine keeps its state, how that state is
rewritten, and how the tick is kept off while it is.

It loads the library, which an entry point may not pay for at import (``system/test_entry_point_import_cost.py``),
so only the subcommand that uses it imports it.
"""

from __future__ import annotations

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path

from imbue.imbue_common.model_update import to_update

from routines.data_types import RoutineState
from routines.errors import InvalidRoutineIdError
from routines.locks import waited_lock
from routines.paths import STATE_DIR, STATE_FILENAME, RoutinesPaths
from routines.primitives import RoutineId
from routines.state import FileStateStore

_DATA_DIRNAME = "data"


@contextmanager
def routine_ticks_held_off(repo_root: Path) -> Generator[None, None, None]:
    """Keep this checkout's routines tick from running for the block.

    The tick skips its pass while another process holds its lock, so a routine state the copy has landed but
    not yet cleared is never reaped here.
    """
    with waited_lock(RoutinesPaths(repo_root=repo_root).tick_lock_path):
        yield


def _without_the_old_machine(state: RoutineState) -> RoutineState:
    return state.model_copy_update(
        to_update(state.field_ref().current_run, None),
        to_update(state.field_ref().chat_id, None),
    )


def clear_runs_in_flight(repo_root: Path, copied_data_paths: Sequence[str]) -> None:
    """Drop what described the old machine from every routine state the copy just brought: its run in flight,
    and the chat a skill routine ran in. Its switch, schedule and history stay.

    ``copied_data_paths`` are relative to the data root. A run in flight names the runner's process and its
    command's process group on the source's machine. The tick here would find no such runner, take the run for
    one a dead runner left behind, and stop whichever process group has that number on this machine.
    """
    state_dir = STATE_DIR.relative_to(_DATA_DIRNAME)
    states = FileStateStore(paths=RoutinesPaths(repo_root=repo_root))
    for copied in copied_data_paths:
        path = Path(copied)
        if path.name != STATE_FILENAME or path.parent.parent != state_dir:
            continue
        try:
            routine_id = RoutineId(path.parent.name)
        except InvalidRoutineIdError:
            continue
        brought = states.read(routine_id)
        if brought.current_run is not None or brought.chat_id is not None:
            states.update(routine_id, _without_the_old_machine)
