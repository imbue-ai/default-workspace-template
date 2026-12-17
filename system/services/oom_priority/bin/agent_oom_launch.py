#!/usr/bin/env python3
"""Agent launch wrapper: tag this process's memory-shedding band, then exec the harness.

Set as an agent type's ``command`` in ``.mngr/settings.toml`` so it becomes the
process mngr runs in the agent's tmux pane. The harness binary to run is this
script's FIRST argument (``claude``, ``codex``, ``pi``); everything after it is
passed through untouched. So the config reads::

    command = "python3 .../agent_oom_launch.py claude"

and mngr splices its own flags (``--settings``, ``--resume`` / ``--session-id``,
...) after that base, exactly as it would after a bare binary name.

It sets its *own* ``oom_score_adj`` to its priority band and records its pid in
the agent-pid registry, then ``exec``s the real harness.

Because it execs in place, the band-tagged process *is* the harness process (same
pid -- ``oom_score_adj`` and the pid both survive ``execve``), so every
subprocess the harness later spawns inherits the agent band by default; the
PreToolUse hook raises those subprocesses the rest of the way to the
most-expendable band. Because the process tags itself at launch, the band is set
before any subprocess exists -- the process that needs tagging is known directly,
with no process tree to inspect.

codex installed from npm is the one harness whose command is not the harness
process: its ``bin/codex.js`` entry point runs the native binary as a child. So
for ``codex`` the wrapper execs that native binary directly, with the environment
the entry point would have given it, keeping the registered pid the one earlyoom
kills.

agy is the one harness whose credential can be an API key no file of its own
holds: an account signed in with a Gemini API key keeps the key in its account
folder, and agy runs on a key only when ``GEMINI_API_KEY`` is exported and its
``modelProvider`` setting is ``gemini``. So for ``agy`` the wrapper looks up the
account the agent is bound to and, when that account holds a key, execs agy with
both.

Harness-agnostic by construction: the band comes from the agent's label
(``MNGR_AGENT_NAME`` + the host records), never from which binary is being run.

ponytail: codex uses its ``command`` as the prefix for BOTH its visible ``--remote``
TUI and its ``app-server`` daemon, so a codex agent registers two pids under one
agent id. Both get the correct band at launch, which is the protection that matters,
and either being shed now produces a ledger record where before there was none.

The prioritizer's engagement re-tag reaches both (``live_pids_by_agent_id``).

One known limit, acceptable because it is strictly better than the unbanded
status quo: shedding is asymmetric and only PROBABLY lands the right way. Killing
the daemon takes the TUI with it (``codex --remote`` exits on lost connection) --
a clean full-agent death. Killing the TUI leaves the daemon orphaned in its
detached sidecar window, still holding memory. Both carry the same band, so
earlyoom picks by memory and the daemon -- the larger one -- goes first, which is
the outcome we want. To make that deterministic rather than lucky, give the daemon
a more-expendable band than the TUI (one more argument here).

Separately, and outside this file: the shed NOTICE is claude-only
(``claude_shed_notice_hook.py`` is a claude SessionStart hook), so a shed codex
agent gets a ledger record but no in-session explanation on its next message.

The band comes from the agent's label, resolved from ``MNGR_AGENT_NAME`` + the
host records (see ``agent_identity``): a chat starts maximally expendable and is
protected later by live UI engagement; a worker or an unidentifiable agent starts
at the least-protected agent tier.

Tagging is best-effort: any failure (no writable ``/proc`` -- e.g. macOS -- or
host records that can't classify the agent) is swallowed so it can never block
the agent from starting. Exec is mandatory: if ``claude`` can't be launched the
failure propagates, since the agent cannot run without it.

Self-contained beyond the stdlib-only ``oom_priority`` package (imported via a
``sys.path`` insert), since this runs under a plain ``python3``.
"""

import json
import logging
import os
import platform
import shutil
import sys
from pathlib import Path

# import-path: no-venv -- its only import beyond the standard library is the stdlib-only `oom_priority`
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from oom_priority import bands
from oom_priority.agent_identity import is_chat_agent, is_primary_agent, is_worker_agent
from oom_priority.registry import record_agent_pid

_logger = logging.getLogger(__name__)


def _band_for(agent_name: str) -> int:
    """Pick the launch band for ``agent_name``.

    - The primary (services) agent is pinned to the never-shed ``PRIMARY_AGENT``
      band (defensive; the primary never actually runs this wrapper).
    - A chat (``user_created``) starts at ``CHAT_AGENT_BASE``, the middle of the
      chat range. The system_interface prioritizer moves it either way from
      there -- down toward the protected floor as the user engages with it, up
      past the worker band toward the aged stage as it is left alone -- so an
      un-re-tagged chat stays middling-expendable rather than pinned to the
      protected floor.
    - Everything else -- a worker, or an agent whose record we cannot read to
      classify -- lands at ``WORKER_AGENT``, the least-protected agent tier: an
      agent we cannot identify must not be shielded by our ignorance."""
    if is_primary_agent(agent_name):
        return bands.PRIMARY_AGENT
    if is_chat_agent(agent_name):
        return bands.CHAT_AGENT_BASE
    return bands.WORKER_AGENT


def _tag_self() -> None:
    """Set this process's band and register its pid (so a later kill of it maps
    back to this agent). No-op when ``MNGR_AGENT_NAME`` is unset."""
    agent_name = os.environ.get("MNGR_AGENT_NAME", "")
    if not agent_name:
        return
    is_worker = is_worker_agent(agent_name)
    band = _band_for(agent_name)
    pid = os.getpid()
    bands.set_oom_score_adj(pid, band)
    # Record the stable agent id too (when mngr exposes it) so the prioritizer can
    # resolve this pid by id to re-tag the chat at runtime.
    record_agent_pid(
        pid, agent_name, is_worker, agent_id=os.environ.get("MNGR_AGENT_ID") or None
    )


# The npm platform package and target triple ``bin/codex.js`` picks for each
# (``sys.platform``, ``platform.machine()``), so the wrapper execs the same native
# binary the entry point would.
_CODEX_NATIVE_TARGETS = {
    ("linux", "x86_64"): ("linux-x64", "x86_64-unknown-linux-musl"),
    ("linux", "aarch64"): ("linux-arm64", "aarch64-unknown-linux-musl"),
    ("darwin", "x86_64"): ("darwin-x64", "x86_64-apple-darwin"),
    ("darwin", "arm64"): ("darwin-arm64", "aarch64-apple-darwin"),
}


def _npm_codex_native_launch() -> tuple[Path, dict[str, str]] | None:
    """The native binary behind an npm-installed ``codex``, and the environment
    its npm entry point would give it; None when ``codex`` is not that install.

    An npm entry point whose native binary for this machine is missing is
    reported on stderr before returning None, since the fallback leaves codex
    unattributed."""
    entry_point = shutil.which("codex")
    if entry_point is None:
        return None
    resolved_entry_point = Path(entry_point).resolve()
    if resolved_entry_point.name != "codex.js":
        return None
    package_root = resolved_entry_point.parents[1]
    target = _CODEX_NATIVE_TARGETS.get((sys.platform, platform.machine()))
    candidates = []
    if target is not None:
        package, triple = target
        candidates = [
            package_root
            / f"node_modules/@openai/codex-{package}/vendor/{triple}/bin/codex",
            package_root / f"vendor/{triple}/bin/codex",
        ]
    native = next((candidate for candidate in candidates if candidate.is_file()), None)
    if native is None:
        _logger.warning(
            "agent_oom_launch: no native codex binary for %s/%s at %s;"
            " launching the npm entry point, so an OOM kill of codex will not"
            " be attributed to this agent",
            sys.platform,
            platform.machine(),
            [str(candidate) for candidate in candidates],
        )
        return None
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("CODEX_MANAGED_BY_")
    }
    env["CODEX_MANAGED_BY_NPM"] = "1"
    env["CODEX_MANAGED_PACKAGE_ROOT"] = str(package_root)
    return native, env


# Where an agy home keeps its Google sign-in. An agent's home holds a link there to the same path in
# its account folder, which is what binds the agent to the account.
_AGY_OAUTH_TOKEN_RELATIVE_PARTS = (
    ".gemini",
    "antigravity-cli",
    "antigravity-oauth-token",
)
# Kept in sync with AGY_GEMINI_API_KEY_FILENAME, GEMINI_API_KEY_ENV_VAR, AGY_GEMINI_BASE_URL_FILENAME,
# GEMINI_BASE_URL_ENV_VAR and AGY_GEMINI_KEY_SETTINGS in ai_integration.harnesses.antigravity.runner,
# which this script cannot import: it runs under a plain python3.
_AGY_GEMINI_API_KEY_FILENAME = "gemini_api_key"
_GEMINI_API_KEY_ENV_VAR = "GEMINI_API_KEY"
_AGY_GEMINI_BASE_URL_FILENAME = "gemini_base_url"
_GEMINI_BASE_URL_ENV_VAR = "GOOGLE_GEMINI_BASE_URL"
_AGY_GEMINI_KEY_SETTINGS = '{"modelProvider":"gemini"}'


def _agy_account_home(agy_home: Path) -> Path:
    """The account folder the sign-in of ``agy_home`` links to, or ``agy_home`` when it links to none."""
    token_path = agy_home.joinpath(*_AGY_OAUTH_TOKEN_RELATIVE_PARTS)
    if not token_path.is_symlink():
        return agy_home
    target = Path(os.readlink(token_path))
    if not target.is_absolute():
        target = token_path.parent / target
    token_part_count = len(_AGY_OAUTH_TOKEN_RELATIVE_PARTS)
    if target.parts[-token_part_count:] != _AGY_OAUTH_TOKEN_RELATIVE_PARTS:
        return agy_home
    return Path(*target.parts[:-token_part_count])


def _with_agy_gemini_key_setting(args: list[str]) -> list[str]:
    """``args`` with agy's Gemini key setting in them.

    agy uses only the last ``--settings`` it is given and drops the earlier ones,
    so the setting is merged into the JSON object of the last ``--settings`` in
    ``args``, or goes ahead of ``args`` when they carry none. A last value that is
    not a JSON object cannot take it: the setting then goes ahead of ``args`` too,
    with a warning, since agy uses that last value in its place."""
    settings_index = None
    settings_prefix = ""
    index = 0
    while index < len(args):
        if args[index] == "--settings" and index + 1 < len(args):
            settings_index, settings_prefix = index + 1, ""
            index += 1
        elif args[index].startswith("--settings="):
            settings_index, settings_prefix = index, "--settings="
        index += 1
    leading_settings = ["--settings", _AGY_GEMINI_KEY_SETTINGS, *args]
    if settings_index is None:
        return leading_settings
    try:
        settings = json.loads(args[settings_index].removeprefix(settings_prefix))
    except json.JSONDecodeError:
        settings = None
    if not isinstance(settings, dict):
        _logger.warning(
            "agent_oom_launch: agy's last --settings value is not a JSON object;"
            " it replaces the Gemini API key setting, so agy may not run on the key"
        )
        return leading_settings
    merged = {**settings, **json.loads(_AGY_GEMINI_KEY_SETTINGS)}
    return [
        *args[:settings_index],
        settings_prefix + json.dumps(merged, separators=(",", ":")),
        *args[settings_index + 1 :],
    ]


def _agy_gemini_key_launch(
    args: list[str],
) -> tuple[list[str], dict[str, str]] | None:
    """The arguments, ``args`` with the key setting added, and the environment
    that run agy on its account's Gemini API key; None when the account holds no
    key, which leaves agy on the account's Google sign-in. An account that names
    an endpoint for its key has agy send the key there in place of Google's API.

    The account is read at every launch, so a key the account is given later, or
    a Google sign-in that replaces it, takes effect when the agent restarts. The settings
    argument lasts for the session and is never saved, so the agent's own
    ``settings.json`` says nothing about which credential it runs on."""
    home = os.environ.get("HOME", "")
    if not home:
        return None
    account_home = _agy_account_home(Path(home))
    # A Google sign-in outranks a key, as it does for every other reader of the account.
    if account_home.joinpath(*_AGY_OAUTH_TOKEN_RELATIVE_PARTS).exists():
        return None
    key_path = account_home / _AGY_GEMINI_API_KEY_FILENAME
    try:
        api_key = key_path.read_text(encoding="utf-8").strip()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, UnicodeDecodeError) as error:
        _logger.warning(
            "agent_oom_launch: could not read the Gemini API key at %s (%s);"
            " launching agy on the account's Google sign-in",
            key_path,
            error,
        )
        return None
    if not api_key:
        return None
    env = {**os.environ, _GEMINI_API_KEY_ENV_VAR: api_key}
    base_url_path = account_home / _AGY_GEMINI_BASE_URL_FILENAME
    try:
        base_url = base_url_path.read_text(encoding="utf-8").strip().rstrip("/")
    except (FileNotFoundError, NotADirectoryError):
        base_url = ""
    except (OSError, UnicodeDecodeError) as error:
        _logger.warning(
            "agent_oom_launch: could not read the Gemini API key's endpoint at %s (%s);"
            " launching agy with the key on Google's API",
            base_url_path,
            error,
        )
        base_url = ""
    if base_url:
        env[_GEMINI_BASE_URL_ENV_VAR] = base_url
    return _with_agy_gemini_key_setting(args), env


def main() -> None:
    # Tag before exec so the band (and registry entry) are in place the instant
    # the harness -- and any child it spawns -- exists. A tagging failure must never
    # stop the agent from launching: the band is an optimization, the harness is not.
    if len(sys.argv) < 2:
        # A misconfigured ``command`` (wrapper with no binary after it). Die loudly
        # rather than exec whatever flag mngr spliced first. SystemExit prints to
        # stderr itself, so this needs no print of its own.
        raise SystemExit("agent_oom_launch: missing harness binary argument")
    binary = sys.argv[1]
    try:
        _tag_self()
    except Exception as error:
        _logger.warning("agent_oom_launch: tagging skipped: %s", error)
    native_launch = _npm_codex_native_launch() if binary == "codex" else None
    if native_launch is not None:
        native, env = native_launch
        os.execve(native, [binary, *sys.argv[2:]], env)
    gemini_key_launch = (
        _agy_gemini_key_launch(sys.argv[2:]) if binary == "agy" else None
    )
    if gemini_key_launch is not None:
        args, env = gemini_key_launch
        os.execvpe(binary, [binary, *args], env)
    os.execvp(binary, [binary, *sys.argv[2:]])


if __name__ == "__main__":
    main()
