# The app describes its own API

Read this before adding or changing a route of an app whose manifest has an
`api_schema_path`.

Every app with an HTTP API serves an OpenAPI document of its routes at
`/api/schema` (the manifest's `api_schema_path`). The document is how a
visiting agent, and any other agent, learns what the app can do without reading
its code. It is built by
`imbue.app_sdk.api_schema.register_api_schema_route(app, DEFAULT_API_SCHEMA_PATH, title=..., description=..., route_table=ROUTE_TABLE)`,
which the scaffold already calls in `runner.py` with the manifest's
`display_name` and `description` and a starting table. It is built from the
live url map on each request, so every route you add is listed automatically.

## Contents

- What each route owes the document
- A worked route
- What enforces it

## What each route owes the document

- **A docstring on the view.** Its first paragraph, as one line, is the
  operation's summary; the whole of it is the operation's description. Write
  both in the user's terms.
- **An entry in `ROUTE_TABLE`**, keyed by `(method, path)` with path parameters
  in `{name}` form:
  - A route that reads or answers JSON gets
    `RouteModels(request_model=..., response_model=..., success_status=...)`,
    plus `alternate_responses` for a second success under another status, or a
    failure whose answer is a model richer than the error shape. The view reads
    its body only through `imbue.app_sdk.routes.parse_request_body(Model)`
    and answers only through
    `imbue.app_sdk.routes.model_response(model, status)`. A refusal or a
    failure is `imbue.app_sdk.routes.error_response(detail, status)`.
  - A page, a file, a stream, a socket or a redirect gets
    `SchemalessRoute(reason=...)`.
  - Define the models as `FrozenModel`s with a `Field(description=...)` per
    attribute. The descriptions are what the document shows.
- **A current table and description.** Update the table when a route's models
  or status change, and the `description` in `app.toml` when a change moves
  what the app is for.

## A worked route

Adding a note and showing one, in the scaffolded `runner.py`: the models, the
two table entries, and the views.

```python
from uuid import uuid4

from imbue.app_sdk.routes import error_response, model_response, parse_request_body


class NewNote(FrozenModel):
    """What adding a note takes."""

    text: str = Field(description="The note's text")


class Note(FrozenModel):
    """One saved note."""

    id: str = Field(description="The id the app gave the note")
    text: str = Field(description="The note's text")


ROUTE_TABLE: RouteTable = {
    # ...the scaffold's entries...
    ("POST", "/api/notes"): RouteModels(request_model=NewNote, response_model=Note, success_status=201),
    ("GET", "/api/notes/{note_id}"): RouteModels(response_model=Note),
}


@app.route("/api/notes", methods=["POST"])
def add_note() -> Response:
    """Add a note.

    Saves the text as a new note and answers it with the id the app gave it.
    """
    new_note = parse_request_body(NewNote)
    if not new_note.text.strip():
        return error_response("a note needs some text", 400)
    note = Note(id=uuid4().hex, text=new_note.text.strip())
    save_note(note)
    return model_response(note, 201)


@app.route("/api/notes/<note_id>")
def show_note(note_id: str) -> Response:
    """Show one note."""
    note = load_note(note_id)
    if note is None:
        return error_response(f"there is no note {note_id}", 404)
    return model_response(note)
```

- `parse_request_body` answers a body it cannot read for you, as a 400 the view
  never sees: `{"detail": "field 'text': Field required"}` for a missing or
  mistyped field, `{"detail": "the request body must be a JSON object"}` for
  anything else. It reads the body whatever its content type, so
  `curl -X POST "$URL/api/notes" -d '{"text": "milk"}'` is enough to try it.
- `error_response(detail, status)` is every refusal of your own (a blank
  value, an unknown id), answered as `{"detail": ...}`; it needs no table
  entry.
- The status `model_response` is given must be the entry's `success_status`
  (200 when the entry names none), and the model the entry's `response_model`.
- A path parameter is `{note_id}` in the table and `<note_id>` in the route.
- A view whose entry names no `request_model` (a `GET`, a `DELETE`) reads no
  body.
- `save_note` and `load_note` are yours to write, over a file under `DATA_DIR`
  (`code.md`, "Where files go").

## What enforces it

Never read the body with `request.get_json` or answer JSON with `jsonify` of a
dict. The helpers check every parse and answer against the table at request
time, and the app checks every answer. So a route that disagrees with the
document, answers JSON by hand, or succeeds without reading its body through
the helper fails its first request instead of shipping a document that lies. A
failure richer than `{"detail"}` (a model extending `ErrorResponse`) is listed
among the route's answers like any other.

The scaffolded test (`assert_api_schema_describes_app`, in `runner_test.py`)
keeps the rest honest, so run it with every change to a route. It fails when:

- the manifest's `description` and the document disagree,
- a route is missing from the document,
- a view has no docstring,
- a route is not in the table, or the table names a route the app lacks,
- a modelled view reads its body around the helper.
