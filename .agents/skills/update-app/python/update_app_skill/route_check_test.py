"""Tests for ``route_check.py``: the calls themselves, against a sender that stands in for the app."""

from __future__ import annotations

import io
import json

import pytest

from update_app_skill import route_check as mod
from update_app_skill.errors import PreviewError


class _App:
    """A list of items behind the routes a scaffolded app would serve, recording each request."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, bytes | None]] = []
        self.items: dict[str, dict[str, object]] = {}

    def send(self, method: str, url: str, body: bytes | None) -> tuple[int, str]:
        self.requests.append((method, url, body))
        path = url.removeprefix("http://app")
        if (method, path) == ("POST", "/api/items"):
            item = {"id": f"item-{len(self.items) + 1}", **json.loads(body or b"{}")}
            self.items[str(item["id"])] = item
            return 201, json.dumps(item)
        if (method, path) == ("GET", "/api/items"):
            return 200, json.dumps({"items": list(self.items.values())})
        if method == "DELETE" and path.removeprefix("/api/items/") in self.items:
            del self.items[path.removeprefix("/api/items/")]
            return 204, ""
        return 404, json.dumps({"detail": "no such item"})


def _run(app: _App, *calls: str) -> tuple[int, list[str]]:
    out = io.StringIO()
    code = mod.run_calls(
        "http://app", [mod.parse_call(call) for call in calls], sender=app.send, out=out
    )
    return code, out.getvalue().splitlines()


def test_each_call_is_made_in_order_and_printed_with_its_status_and_body() -> None:
    app = _App()

    code, lines = _run(
        app,
        'POST /api/items {"title": "Milk"}',
        "GET /api/items",
        "delete /api/items/nope",
    )

    assert code == 0
    assert lines == [
        '1. POST /api/items {"title": "Milk"} -> 201 {"id": "item-1", "title": "Milk"}',
        '2. GET /api/items -> 200 {"items": [{"id": "item-1", "title": "Milk"}]}',
        '3. DELETE /api/items/nope -> 404 {"detail": "no such item"}',
    ]
    assert app.requests[0] == ("POST", "http://app/api/items", b'{"title": "Milk"}')
    assert app.requests[1][2] is None


def test_a_later_call_acts_on_what_an_earlier_one_answered() -> None:
    app = _App()

    code, lines = _run(
        app,
        'POST /api/items {"title": "Milk"}',
        "GET /api/items",
        "DELETE /api/items/{2.items.0.id}",
        'POST /api/items {"title": "after {1.id}"}',
    )

    assert code == 0
    assert lines[2] == "3. DELETE /api/items/item-1 -> 204"
    assert app.requests[3][2] == b'{"title": "after item-1"}'


def test_a_reference_to_a_value_that_is_not_text_is_filled_as_json() -> None:
    answers: list[object] = [{"count": 3, "tags": ["a"]}]

    assert mod.fill_references(
        '{"n": {1.count}, "t": {1.tags}}', answers, mod.body_text
    ) == ('{"n": 3, "t": ["a"]}')


def test_a_reference_is_filled_as_one_path_segment_and_as_valid_json_in_a_body() -> (
    None
):
    app = _App()
    app.items["a/b c"] = {"id": "a/b c", "title": 'say "hi"'}

    code, _ = _run(
        app,
        "GET /api/items",
        "DELETE /api/items/{1.items.0.id}",
        'POST /api/items {"title": "copy of {1.items.0.title}"}',
    )

    assert code == 0
    assert app.requests[1][1] == "http://app/api/items/a%2Fb%20c"
    assert json.loads(app.requests[2][2] or b"") == {"title": 'copy of say "hi"'}


def test_a_call_naming_a_field_no_earlier_call_answered_ends_the_run_there() -> None:
    app = _App()

    code, lines = _run(
        app, "GET /api/items", "DELETE /api/items/{1.id}", "GET /api/items"
    )

    assert code == 1
    assert len(app.requests) == 1
    assert "what call 1 answered has no 'id' there" in lines[1]


def test_a_call_that_gets_no_answer_ends_the_run() -> None:
    def refuse(method: str, url: str, body: bytes | None) -> tuple[int, str]:
        raise ConnectionRefusedError("connection refused")

    out = io.StringIO()
    code = mod.run_calls(
        "http://app", [mod.parse_call("GET /api/items")], sender=refuse, out=out
    )

    assert code == 1
    assert "no answer: connection refused" in out.getvalue()


def test_a_long_body_is_cut_and_says_how_much_was_left_out() -> None:
    out = io.StringIO()
    mod.run_calls(
        "http://app",
        [mod.parse_call("GET /api/items")],
        sender=lambda method, url, body: (200, "x" * 2500),
        out=out,
    )

    assert out.getvalue().endswith("... (500 more characters)\n")


@pytest.mark.parametrize(
    "text", ["/api/items", "FETCH /api/items", "GET api/items", ""]
)
def test_a_call_with_no_method_or_no_rooted_path_is_refused(text: str) -> None:
    with pytest.raises(PreviewError):
        mod.parse_call(text)
