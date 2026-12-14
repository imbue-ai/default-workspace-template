"""Call an app's routes on a private instance of it, and print what each answered.

``preview_app.py check`` boots a private instance from a checkout, makes each ``--call``
in turn, prints its status and body, and takes the instance down, so checking routes the
workspace is not serving yet is one command with nothing left running after it.

A call is a method, a path and, for a call that sends one, a JSON body:

    GET /api/items
    POST /api/items {"title": "Milk"}
    DELETE /api/items/{2.id}

``{2.id}`` stands for the ``id`` field of what the second call answered, and a longer
path reaches further in (``{1.items.0.id}``), so a later call can act on what an earlier
one made. In a path the value is one percent-encoded segment; in a body a string is
escaped to sit inside a JSON string, and any other value is written as JSON.
"""

from __future__ import annotations

import http.client
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from update_app_skill.errors import PreviewError
from update_app_skill.preview_app import Instances, down, live_preview_url
from update_app_skill.preview_boot import up

_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_CALL = re.compile(r"^\s*(\S+)\s+(\S+)(?:\s+(.*\S))?\s*$", re.DOTALL)
_REFERENCE = re.compile(r"\{(\d+)((?:\.[A-Za-z0-9_-]+)+)\}")
# Enough of a body to read every field of a record, without a whole fetched set filling the output.
_BODY_SHOWN_CHARS = 2000
_CALL_TIMEOUT_SECONDS = 30.0

# Makes one request (method, URL, body) and answers its status and body text.
Sender = Callable[[str, str, bytes | None], tuple[int, str]]


@dataclass(frozen=True)
class RouteCall:
    method: str
    path: str
    body: str | None


def parse_call(text: str) -> RouteCall:
    """The call ``text`` writes; raises PreviewError for one that names no method and path."""
    match = _CALL.match(text)
    if match is None:
        raise PreviewError(
            f"a call is a method and a path, then a JSON body if it sends one; got {text!r}"
        )
    method, path, body = match.group(1).upper(), match.group(2), match.group(3)
    if method not in _METHODS:
        raise PreviewError(f"{text!r} starts with no method ({', '.join(_METHODS)})")
    if not path.startswith("/"):
        raise PreviewError(
            f"the path of {text!r} must start with '/': it is under the app's own address"
        )
    return RouteCall(method=method, path=path, body=body)


def _referenced(answers: Sequence[object], match: re.Match[str]) -> object:
    number = int(match.group(1))
    if not 1 <= number <= len(answers):
        raise PreviewError(
            f"{match.group(0)} names call {number}, and only {len(answers)} came before it"
        )
    value = answers[number - 1]
    for key in match.group(2).strip(".").split("."):
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and key.isdigit() and int(key) < len(value):
            value = value[int(key)]
        else:
            raise PreviewError(
                f"{match.group(0)}: what call {number} answered has no {key!r} there"
            )
    return value


def path_segment(value: object) -> str:
    """``value`` as one path segment: a string as itself, anything else as JSON, percent-encoded."""
    text = value if isinstance(value, str) else json.dumps(value)
    return urllib.parse.quote(text, safe="")


def body_text(value: object) -> str:
    """``value`` in a JSON body: a string escaped to sit inside a JSON string, anything else as JSON."""
    return json.dumps(value)[1:-1] if isinstance(value, str) else json.dumps(value)


def fill_references(
    text: str, answers: Sequence[object], encode: Callable[[object], str]
) -> str:
    """``text`` with each ``{<call>.<field>}`` replaced by that field of what the call answered, as ``encode`` writes it."""
    return _REFERENCE.sub(lambda match: encode(_referenced(answers, match)), text)


def send(method: str, url: str, body: bytes | None) -> tuple[int, str]:
    request = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=_CALL_TIMEOUT_SECONDS) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as answered:
        return answered.code, answered.read().decode("utf-8", "replace")


def run_calls(
    base_url: str, calls: Sequence[RouteCall], *, sender: Sender, out: TextIO
) -> int:
    """Make each call in turn and print what it answered; 1 once a call cannot be made or gets no answer."""
    answers: list[object] = []
    for number, call in enumerate(calls, start=1):
        try:
            path = fill_references(call.path, answers, path_segment)
            body = (
                fill_references(call.body, answers, body_text)
                if call.body is not None
                else None
            )
        except PreviewError as exc:
            out.write(f"{number}. {call.method} {call.path} -> not made: {exc}\n")
            return 1
        shown = f"{call.method} {path}" + (f" {body}" if body is not None else "")
        try:
            status, text = sender(
                call.method,
                f"{base_url}{path}",
                body.encode("utf-8") if body is not None else None,
            )
        except (OSError, http.client.HTTPException) as exc:
            out.write(f"{number}. {shown} -> no answer: {exc}\n")
            return 1
        try:
            answers.append(json.loads(text))
        except ValueError:
            answers.append(None)
        if len(text) > _BODY_SHOWN_CHARS:
            text = f"{text[:_BODY_SHOWN_CHARS]}... ({len(text) - _BODY_SHOWN_CHARS} more characters)"
        out.write(f"{number}. {shown} -> {status} {text.strip()}".rstrip() + "\n")
    return 0


def check(
    app_name: str,
    worktree: Path,
    repo_root: Path,
    calls: Sequence[str],
    *,
    instances: Instances,
    sender: Sender,
) -> int:
    """Boot a private instance of the app from ``worktree``, make each call, and take the instance down."""
    parsed = [parse_call(text) for text in calls]
    code = up(app_name, worktree, repo_root, is_private=True, instances=instances)
    if code != 0:
        return code
    try:
        base_url = live_preview_url(repo_root, app_name)
        if base_url is None:
            raise PreviewError(
                f"the instance of {app_name!r} came up but recorded no port."
            )
        code = run_calls(base_url, parsed, sender=sender, out=sys.stdout)
    finally:
        down_code = down(app_name, repo_root, instances=instances)
    return code or down_code
