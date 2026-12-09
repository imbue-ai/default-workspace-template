"""The names of the shell's desktop state files, under its state directory (desktop contracts.md section 4).

The shell's stores read and write them by these names, and a workspace migration leaves exactly these behind in its
data copy and brings them across through the shell's import instead. Kept free of imports, so a command that only needs
the names pays for nothing else.
"""

from typing import Final

DESKTOPS_FILENAME: Final[str] = "desktops.json"
DESKTOP_THEMES_FILENAME: Final[str] = "desktop_themes.json"
DEFAULT_SHORTCUTS_OFFERED_FILENAME: Final[str] = "default_shortcuts_offered.json"
USERS_FILENAME: Final[str] = "users.json"
CLIENTS_FILENAME: Final[str] = "clients.json"
# Written once the visitors' desktops from before desktop owners have been given their visitors, so the fill-in
# runs on one start only: a visitor's record still names a desktop the owner deleted, whose id the owner may reuse.
VISITOR_DESKTOPS_ADOPTED_FILENAME: Final[str] = "visitor_desktops_adopted"
CARRIED_ARRANGEMENTS_FILENAME: Final[str] = "carried_arrangements.json"
# One layout per desktop per client, ``placements/<desktop_id>/<client_id>.json``.
PLACEMENTS_DIRNAME: Final[str] = "placements"
# One file per client, ``window_paths/<client_id>.json``.
WINDOW_PATHS_DIRNAME: Final[str] = "window_paths"

DESKTOP_STATE_FILENAMES: Final[tuple[str, ...]] = (
    DESKTOPS_FILENAME,
    DESKTOP_THEMES_FILENAME,
    DEFAULT_SHORTCUTS_OFFERED_FILENAME,
    USERS_FILENAME,
    CLIENTS_FILENAME,
    VISITOR_DESKTOPS_ADOPTED_FILENAME,
    CARRIED_ARRANGEMENTS_FILENAME,
)
DESKTOP_STATE_DIRNAMES: Final[tuple[str, ...]] = (PLACEMENTS_DIRNAME, WINDOW_PATHS_DIRNAME)
DESKTOP_STATE_FILE_GLOBS: Final[tuple[str, ...]] = (f"{PLACEMENTS_DIRNAME}/*/*.json", f"{WINDOW_PATHS_DIRNAME}/*.json")
