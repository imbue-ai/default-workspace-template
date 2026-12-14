"""Running commands and reading files on the old workspace, over the brokered SSH session."""

from __future__ import annotations

import argparse
import subprocess
from typing import NamedTuple, Sequence

# The old workspace could not be reached at all (host offline, or -- most often
# in a long pass -- an expired SSH grant). Distinct from a generic failure so the
# worker can re-broker the grant and retry rather than reporting stuck.
EXIT_SSH_UNREACHABLE = 3


def build_ssh_argv(
    host: str, user: str, port: int, key_path: str, remote_command: str
) -> list[str]:
    """Build the argv that runs ``remote_command`` on the source workspace.

    ``BatchMode=yes`` keeps a failed or expired grant from hanging on a password
    prompt, and the two host-key options keep a re-brokered grant on a re-created
    container from tripping a known-hosts mismatch -- the grant itself is the
    authorization, and it is time-limited by the hub.
    """
    return [
        *ssh_command_prefix(port, key_path),
        f"{user}@{host}",
        "--",
        remote_command,
    ]


def ssh_command_prefix(port: int, key_path: str) -> list[str]:
    return [
        "ssh",
        "-i",
        key_path,
        "-p",
        str(port),
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "UserKnownHostsFile=/dev/null",
    ]


class SshTarget(NamedTuple):
    """The brokered SSH connection to the source workspace."""

    host: str
    user: str
    port: int
    key_path: str


def ssh_target(args: argparse.Namespace) -> SshTarget:
    return SshTarget(
        host=args.ssh_host,
        user=args.ssh_user,
        port=args.ssh_port,
        key_path=args.ssh_key,
    )


class SshError(Exception):
    """The source workspace could not be reached (offline host, or expired grant)."""


class RemoteCommandError(Exception):
    """A command that has to succeed on the source workspace exited non-zero."""


def run_remote(
    target: SshTarget, remote_command: str, *, is_checked: bool = False
) -> str:
    """Run one shell command on the source and return its stdout.

    Raises :class:`SshError` when ssh itself fails to connect. A non-zero exit
    from the *remote command* is not an error here: several probes (a missing
    file, an empty glob) legitimately exit non-zero, and the callers read the
    stdout they got. A command whose empty output would be read as an answer
    passes ``is_checked`` and gets :class:`RemoteCommandError` instead.

    stdout is decoded with ``errors="replace"`` rather than ``text=True``: some
    commands ``cat`` files the caller named without knowing their type (the audit
    scan walks the whole baseline set, which includes committed PNGs), and a
    strict utf-8 decode would abort the entire pass on the first binary byte.
    Callers grep or json-parse the result, so a replacement char in a binary blob
    is harmless; a crash is not.
    """
    result = subprocess.run(
        build_ssh_argv(
            target.host, target.user, target.port, target.key_path, remote_command
        ),
        capture_output=True,
        check=False,
    )
    # OpenSSH reserves 255 for its own failures (connect refused, auth denied,
    # host unreachable); anything else is the remote command's own exit code.
    if result.returncode == 255:
        raise SshError(
            result.stderr.decode("utf-8", "replace").strip()
            or "ssh failed to connect to the source workspace"
        )
    if is_checked and result.returncode != 0:
        raise RemoteCommandError(
            f"`{remote_command}` exited {result.returncode} on the source workspace: "
            + result.stderr.decode("utf-8", "replace").strip()
        )
    return result.stdout.decode("utf-8", "replace")


_FILE_SENTINEL = "===MIGRATE-WORKSPACE-FILE==="

# How many files one batched remote read asks for. Batching is what keeps a
# large audit set from costing one ssh handshake per file; the cap keeps the
# generated shell command well inside the remote shell's argument limit.
_READ_BATCH_SIZE = 60


def _read_file_command(path: str) -> str:
    """Shell snippet that emits one sentinel-delimited section for ``path``.

    The trailing ``echo`` after ``cat`` is load-bearing: many of the files read
    this way (``data.json`` in particular) have no final newline, so without it
    the next file's ``echo <sentinel>`` would print onto the same line as this
    file's last byte -- the sentinel would no longer start its line, and
    :func:`_split_file_stream` would fold the following file into this one. The
    extra newline it introduces is immaterial to callers, which json-parse or
    grep the result, and :func:`_split_file_stream` normalises trailing newlines
    away in any case.
    """
    quoted = shell_quote(path)
    return (
        f"if [ -f {quoted} ]; then "
        f"echo {shell_quote(_FILE_SENTINEL + ' ' + path)}; cat {quoted}; echo; fi"
    )


def read_remote_files(target: SshTarget, paths: Sequence[str]) -> dict[str, str]:
    """Read many remote files in as few round trips as possible, keyed by path.

    Remote reads go over the network, so batching matters: one handshake per file
    would dominate the whole pass. Each file is emitted between sentinel lines so
    the concatenated stream can be split back apart; a missing or unreadable file
    simply yields no section, and the caller reports it as unread rather than
    treating it as empty.
    """
    contents: dict[str, str] = {}
    unique = list(dict.fromkeys(paths))
    for start in range(0, len(unique), _READ_BATCH_SIZE):
        batch = unique[start : start + _READ_BATCH_SIZE]
        script = "; ".join(_read_file_command(path) for path in batch)
        contents.update(_split_file_stream(run_remote(target, script)))
    return contents


def _split_file_stream(stream: str) -> dict[str, str]:
    """Split a sentinel-delimited concatenation of remote file contents by path."""
    contents: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in stream.splitlines():
        if line.startswith(_FILE_SENTINEL + " "):
            if current is not None:
                contents[current] = "\n".join(buffer)
            current = line[len(_FILE_SENTINEL) + 1 :]
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        contents[current] = "\n".join(buffer)
    return contents


def shell_quote(value: str) -> str:
    """Single-quote ``value`` for a POSIX shell."""
    return "'" + value.replace("'", "'\\''") + "'"


def split_sections(stream: str, count: int) -> list[list[str]]:
    """Split a ``---``-delimited batched-probe stream into ``count`` line lists."""
    sections: list[list[str]] = [[]]
    for line in stream.splitlines():
        if line.strip() == "---":
            sections.append([])
        elif line.strip():
            sections[-1].append(line.strip())
    while len(sections) < count:
        sections.append([])
    return sections[:count]
