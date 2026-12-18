"""Check that a tree's supervisord config would boot, without starting supervisord.

For flows that bring a whole tree in and must not land one that runs nothing. Never
`supervisord -t`: in supervisord, `-t` means `--strip_ansi`, and it launches the daemon.
"""

import os
import shutil
import subprocess
from pathlib import Path

SUPERVISORD_CONF = "system/supervisord.conf"

# realize() and process_config() check the config without starting the daemon. Every
# program lives in a supervisord.conf.d drop-in, so zero programs means the [include]
# matched no files.
_CHECK_SCRIPT = """\
import sys

config = sys.argv[1]

try:
    from supervisor.options import ServerOptions
except Exception:
    sys.exit(0)

options = ServerOptions()
options.configfile = config
options.realize(args=[])
options.process_config(do_usage=False)

groups = options.configroot.supervisord.process_group_configs
if not groups:
    sys.stderr.write(
        config + " realized zero programs -- "
        "the [include] glob matched no drop-ins\\n"
    )
    sys.exit(1)
"""


def boot_check_interpreter() -> str:
    """The interpreter behind the installed supervisord, which has the supervisor library.

    Not `uv run`: that would resolve and build the whole project environment to import
    one library, which is slow on a cold tree and can fail on an unrelated build error.
    """
    supervisord = shutil.which("supervisord")
    if supervisord is None:
        return "python3"
    try:
        with open(supervisord, encoding="utf-8", errors="replace") as handle:
            shebang = handle.readline()
    except OSError:
        return "python3"
    if shebang.startswith("#!"):
        words = shebang[2:].split()
        if words and os.access(words[0], os.X_OK):
            return words[0]
    return "python3"


def realizes_programs(tree: Path) -> bool:
    """Whether the tree's supervisord config realizes at least one program.

    True when the tree has no config, or the interpreter has no supervisor library to
    check with: config holes in an app are acceptable, a base that runs nothing is not.
    The reason for a failure is on stderr.
    """
    if not (tree / SUPERVISORD_CONF).is_file():
        return True
    completed = subprocess.run(
        [boot_check_interpreter(), "-", SUPERVISORD_CONF],
        input=_CHECK_SCRIPT,
        text=True,
        cwd=tree,
    )
    return completed.returncode == 0
