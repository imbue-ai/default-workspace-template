"""See what the workspace's apps, background services, agents and routines are reporting, spot what is failing, and read the original log lines.

Services run from /home/user/workspace (the repo root). Conventions:

- Persistent state (anything written and read across runs -- cursors,
  caches, snapshots, user records): read and write it under ``DATA_DIR``
  (defined below), never a hardcoded ``data/.apps/logs/`` at the
  call site. ``DATA_DIR`` defaults to ``data/.apps/logs/`` but
  honors the ``LOGS_DATA_DIR`` env var, so an editing agent can point a
  throwaway instance at a *copy* of the data instead of the live store
  (see the update-app skill). Do NOT use ``Path(__file__)``-based
  paths for state -- the bug to avoid is one process writing to
  ``/home/user/workspace/data/.apps/...`` while another reads from
  ``/home/user/workspace/system/apps/<pkg>/data/...``.
- Static assets shipped alongside this file (templates, default
  configs, bundled JSON): ``Path(__file__).parent / "assets/..."`` is
  fine and is the right pattern.
- Listen port: bind ``PORT`` (defined below), which defaults to this
  app's assigned port but honors the ``LOGS_PORT`` env var, so
  an editing agent can boot a throwaway instance on a *spare* port
  alongside the live one (see the update-app skill). Never hardcode
  the port at the ``run_simple`` call.

This is a synchronous Flask app served by the threaded Werkzeug server.
The app owns its own browser origin (the forwarder routes
``http://logs.<workspace-host>/`` straight to this port), so it serves
at ``/`` and root-absolute URLs, cookies, and service workers all work
unmodified -- nothing rewrites anything. Use ``flask_sock`` if you need
WebSockets.
"""

import base64
import hashlib
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app_schema.api_schema import (
    DEFAULT_API_SCHEMA_PATH,
    RouteModels,
    RouteTable,
    SchemalessRoute,
    register_api_schema_route,
)
from app_schema.routes import error_response, model_response, parse_request_body
from flask import Flask, Response, abort, request, send_file
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.logging import setup_logging
from loguru import logger
from pydantic import Field
from werkzeug.serving import run_simple

from logs.ask import translate
from logs.claude_p import ClaudeCLIError
from logs.store import PROBLEM_LEVELS, SHOW_KINDS, LogFilter, load

# Persistent state for this app lives under DATA_DIR. It defaults to
# ``data/.apps/logs/`` but is overridable via the ``LOGS_DATA_DIR`` env var
# so a throwaway instance can run against a *copy* of the data while editing --
# see the update-app skill. Always read/write state through DATA_DIR;
# never hardcode ``data/.apps/logs/`` at a call site, or the override is
# bypassed. A writing call site should ``DATA_DIR.mkdir(parents=True,
# exist_ok=True)`` before writing.
DATA_DIR = Path(os.environ.get("LOGS_DATA_DIR", "data/.apps/logs"))

# Listen port. Defaults to this app's assigned port but is overridable via
# the ``LOGS_PORT`` env var so an editing agent can boot a throwaway
# instance on a spare port next to the live one (see the update-app skill).
# Never hardcode the port at the ``run_simple`` call, or the override is bypassed.
PORT = int(os.environ.get("LOGS_PORT", "8082"))

# The browser-side modules the workspace shell builds and every app serves from
# its own origin: the app contract (how a page talks to the shell framing it) and
# the element context menu (the right-click menu whose last rows hand the
# clicked element to a chat). A module import is a fetch without cookies, which
# the forwarder refuses across origins, so they are served here rather than from
# the shell. Relative to the repo root the service runs from, like DATA_DIR.
SHELL_STATIC_MODULES_DIR = Path("system/apps/system_interface/imbue/system_interface/static/_static")
SHELL_STATIC_MODULE_NAMES = ('app_contract.js', 'context_menu.js')

# The script every page serves (keep it on every page): it connects the page to
# the shell, reports where the page is on the handshake so the shell can reopen
# this app's window at the same place, and installs the element context menu.
# A page visited outside the shell runs it harmlessly: nothing arrives, and the
# menu's Explain and Modify rows grey out.
SHELL_PAGE_SCRIPT_BODY = """
  import { connectToShell } from "/_static/app_contract.js";
  import { installElementContextMenu } from "/_static/context_menu.js";
  let handshake = null;
  const connection = connectToShell({
    onHandshake: (received) => {
      handshake = received;
      connection.location(location.pathname + location.search, document.title);
    },
  });
  installElementContextMenu({ connection, handshake: () => handshake });
"""
SHELL_PAGE_SCRIPT = f'<script type="module">{SHELL_PAGE_SCRIPT_BODY}</script>'


def inline_script_source(body: str) -> str:
    """The Content-Security-Policy source admitting one inline <script> whose body is exactly ``body``."""
    return "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'"


# Every HTML page is served under this policy (the app is reachable from the
# internet once the workspace is shared): scripts only from this origin plus the
# inline blocks listed here by hash, fetches, sockets and images only from this
# origin, inline styles, frames of any http(s) page, no plugins. Anything else a
# page pulls in (a CDN script, Google Fonts, an image hosted elsewhere, a
# third-party API called from the browser) is blocked until its origin is added
# to the matching directive; a new inline <script> needs its
# ``inline_script_source`` added.
# The browser posts every block to ``/_csp-report`` below, which logs it on
# stderr (the supervisor log), so a blocked resource is never silent; the
# ``'report-sample'`` makes the browser include where a blocked inline script
# is and how it starts, since the report otherwise names it only as "inline".
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    f"script-src 'self' 'report-sample' {inline_script_source(SHELL_PAGE_SCRIPT_BODY)}; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-src http: https:; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; "
    "report-uri /_csp-report"
)
BROWSER_EXTENSION_SCHEMES = ("chrome-extension:", "moz-extension:", "safari-web-extension:")


STATIC_DIR = Path(__file__).parent / "static"


class Actor(FrozenModel):
    """Who did something."""

    kind: str = Field(description="person, agent, routine or system")
    id: str = Field(description="Stable id of the actor")
    name: str = Field(description="Name shown to people")
    on_behalf_of: str | None = Field(default=None, description="For an agent, the person (and chat) it was working for")


class Entry(FrozenModel):
    """One log line or recorded event, with its text and severity exactly as written."""

    seq: int = Field(description="Position in the timeline; a stable cursor")
    id: str = Field(description="Stable unique id")
    ts: str = Field(description="When, ISO 8601 UTC")
    source: str = Field(description="The program or record it came from")
    source_label: str = Field(description="The source's name as people know it")
    source_kind: str = Field(description="app, service, agent, routine, system or audit")
    stream: str = Field(description="stdout, stderr or event")
    level: str | None = Field(description="Severity exactly as the program wrote it; null when it wrote none")
    category: str = Field(description="log (a program's own output), activity (someone did something) or change (something was changed)")
    event_type: str | None = Field(description="The record's own type, e.g. 'commit', 'Edit', 'process_shed'")
    actor: Actor | None = Field(description="Who did it, when the record itself names them; null otherwise")
    message: str = Field(description="The line's text exactly as written; empty when withheld")
    fields: dict[str, Any] = Field(description="Structured extras")
    agent_id: str | None = Field(description="The agent involved, if any")
    chat_id: str | None = Field(description="The chat involved, if any")
    origin: dict[str, Any] = Field(description="Where the original record lives")
    withheld: bool = Field(description="True when the line looks like it contains a secret; its text is not sent")


class EntryDetail(Entry):
    """One entry with its original record, untouched (empty when withheld)."""

    raw: str = Field(description="The original line or record")


class QueryRequest(FrozenModel):
    """Which entries to show: every filter in the list must match (quick filters, text searches, questions)."""

    filters: list[LogFilter] = Field(default_factory=list, description="Filters that must all match")
    before: int | None = Field(default=None, description="Only entries older than this seq (paging cursor)")
    limit: int = Field(default=200, description="Page size, at most 1000")


class EntriesPage(FrozenModel):
    """A page of the timeline, newest first."""

    entries: list[Entry] = Field(description="The matching entries on this page")
    total: int = Field(description="How many entries match all the filters")
    next_before: int | None = Field(description="Pass as 'before' for the next older page; null at the end")


class FacetsRequest(FrozenModel):
    """The filters in force, for counting what each menu option would give."""

    filters: list[LogFilter] = Field(default_factory=list, description="Filters that must all match")


class ActorCount(FrozenModel):
    """One actor and how many matching entries are theirs."""

    actor: Actor = Field(description="Who")
    count: int = Field(description="Matching entries, with every other filter applied")
    synthetic: bool = Field(description="Made up for the sample")


class SourceCount(FrozenModel):
    """One source and how many matching entries came from it."""

    name: str = Field(description="Program name")
    label: str = Field(description="Name shown to people")
    kind: str = Field(description="app, service, agent, routine, system or audit")
    count: int = Field(description="Matching entries, with every other filter applied")


class ShowCount(FrozenModel):
    """One kind of line and how many lines of it there are."""

    kind: str = Field(description="problem, change, activity, none, info, debug or ping")
    count: int = Field(description="Lines of this kind, with every other filter applied")


class FacetsResponse(FrozenModel):
    """Counts for the Who, App and Show sections of the Filters panel."""

    actors: list[ActorCount] = Field(description="Every actor with matches, busiest first")
    sources: list[SourceCount] = Field(description="Every source with matches, busiest first")
    show: list[ShowCount] = Field(description="Every kind of line, in the Show section's order")


class HistogramRequest(FrozenModel):
    """The filters in force and how many bars to draw."""

    filters: list[LogFilter] = Field(default_factory=list, description="Filters that must all match")
    buckets: int = Field(default=96, description="Number of bars, at most 400")


class Bin(FrozenModel):
    """One bar of the chart."""

    start: str = Field(description="Start of the bar's time span, ISO 8601 UTC")
    total: int = Field(description="Matching entries in the span")
    problems: int = Field(description="Of those, lines whose written severity is a warning or worse")
    changes: int = Field(description="Of those, changes")


class HistogramResponse(FrozenModel):
    """The chart over the time window in force (or the whole timeline)."""

    start: str = Field(description="Start of the charted window")
    end: str = Field(description="End of the charted window")
    bins: list[Bin] = Field(description="The bars, oldest first")


class MetaResponse(FrozenModel):
    """What the timeline holds."""

    taken_at: str = Field(description="When the sample was taken")
    total: int = Field(description="Entries in all")
    pings: int = Field(description="Status pings: web servers' request lines (hidden by default)")

    first_ts: str = Field(description="Oldest entry")
    last_ts: str = Field(description="Newest entry")


class AskRequest(FrozenModel):
    """A question about what happened, in plain words."""

    question: str = Field(description="e.g. 'what happened right before Articles stopped?'")


class AskResponse(FrozenModel):
    """The exact filter a question was translated into."""

    question: str = Field(description="The question as asked")
    filter: LogFilter = Field(description="The exact filter the timeline applies for it")
    readback: str = Field(description="One plain sentence saying what the filter selects")
    unsure: str | None = Field(description="What part of the question the filter could not express, if any")
    dropped: list[str] = Field(description="Values the translator proposed that the timeline does not know")
    model: str = Field(description="The model that translated the question")
    cached: bool = Field(description="Whether this translation was reused from an earlier identical question")


class HealthResponse(FrozenModel):
    """What the health probe answers."""

    status: str = Field(description="Always 'ok'")


# What every route exchanges, which the app's API document publishes and every parse and answer
# is checked against (build-app skill, "The app describes its own API").
ROUTE_TABLE: RouteTable = {
    ("GET", "/"): SchemalessRoute(reason="the app's page"),
    ("GET", "/_static/{basename}"): SchemalessRoute(reason="a browser-side module the shell builds"),
    ("GET", "/health"): RouteModels(response_model=HealthResponse),
    ("GET", "/assets/{name}"): SchemalessRoute(reason="the page's scripts and styles"),
    ("GET", "/api/meta"): RouteModels(response_model=MetaResponse),
    ("POST", "/api/query"): RouteModels(request_model=QueryRequest, response_model=EntriesPage),
    ("POST", "/api/facets"): RouteModels(request_model=FacetsRequest, response_model=FacetsResponse),
    ("POST", "/api/histogram"): RouteModels(request_model=HistogramRequest, response_model=HistogramResponse),
    ("GET", "/api/entries/{seq}"): RouteModels(response_model=EntryDetail),
    ("POST", "/api/ask"): RouteModels(request_model=AskRequest, response_model=AskResponse),
    ("POST", "/_csp-report"): SchemalessRoute(reason="the browser's report of what the page's policy blocked"),
}

app = Flask("logs", static_folder=None)
# The app describes its own API: an OpenAPI document of every route below, served at the
# manifest's api_schema_path.
register_api_schema_route(
    app, DEFAULT_API_SCHEMA_PATH, title='Logs', description="See what the workspace's apps, background services, agents and routines are reporting, spot what is failing, and read the original log lines.", route_table=ROUTE_TABLE
)


@app.after_request
def add_content_security_policy(response: Response) -> Response:
    if response.mimetype == "text/html":
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    return response


@app.route("/")
def index() -> Response:
    """The app's page: every log line in the workspace, newest first, with search, filters and a chart."""
    page = (STATIC_DIR / "index.html").read_text().replace("<!--SHELL_PAGE_SCRIPT-->", SHELL_PAGE_SCRIPT)
    return Response(page, mimetype="text/html")


@app.route("/assets/<name>")
def asset(name: str) -> Response:
    """One of the page's scripts or styles."""
    path = STATIC_DIR / name
    if "/" in name or not path.is_file():
        abort(404)
    mimetype = "text/javascript" if name.endswith(".js") else "text/css" if name.endswith(".css") else "application/octet-stream"
    response = send_file(path.absolute(), mimetype=mimetype)
    response.headers["Cache-Control"] = "no-cache"
    return response


def _entry(e: dict[str, Any]) -> Entry:
    public = {k: v for k, v in e.items() if not k.startswith("_")}
    if e["withheld"]:
        public["message"] = ""
    return Entry(**public)


@app.route("/api/meta")
def meta() -> Response:
    """What the timeline holds: its size, time span, and how many status pings there are."""
    store = load(DATA_DIR)
    pings = sum(1 for e in store.entries if e["_ping"])
    return model_response(MetaResponse(taken_at=store.meta["taken_at"], total=len(store.entries), pings=pings,
                                       first_ts=store.entries[0]["ts"], last_ts=store.entries[-1]["ts"]))


@app.route("/api/query", methods=["POST"])
def query() -> Response:
    """A page of the timeline, newest first, matching every filter given."""
    body = parse_request_body(QueryRequest)
    limit = max(1, min(body.limit, 1000))
    matched = load(DATA_DIR).matching(body.filters)
    older = [e for e in matched if body.before is None or e["seq"] < body.before]
    page = older[::-1][:limit]
    next_before = page[-1]["seq"] if len(page) == limit and len(older) > limit else None
    return model_response(EntriesPage(entries=[_entry(e) for e in page], total=len(matched), next_before=next_before))


@app.route("/api/facets", methods=["POST"])
def facets() -> Response:
    """How many entries each person, agent and app would give, with every other filter applied."""
    body = parse_request_body(FacetsRequest)
    store = load(DATA_DIR)
    actors: dict[str, dict[str, Any]] = {}
    for e in store.matching(body.filters, skip="actors"):
        if e["actor"] is None:
            continue
        a = actors.setdefault(e["actor"]["id"], {"actor": e["actor"], "count": 0, "synthetic": False})
        a["count"] += 1
        a["synthetic"] = a["synthetic"] or bool(e["fields"].get("synthetic"))
    sources: dict[str, dict[str, Any]] = {}
    for e in store.matching(body.filters, skip="sources"):
        s = sources.setdefault(e["source"], {"name": e["source"], "label": e["source_label"], "kind": e["source_kind"], "count": 0})
        s["count"] += 1
    kind_counts = {k: 0 for k in SHOW_KINDS}
    for e in store.matching(body.filters, skip="show"):
        kind_counts[e["_kind"]] += 1
    actor_counts = sorted(actors.values(), key=lambda a: -int(a["count"]))
    source_counts = sorted(sources.values(), key=lambda s: -int(s["count"]))
    return model_response(FacetsResponse(
        actors=[ActorCount.model_validate(a) for a in actor_counts],
        sources=[SourceCount.model_validate(s) for s in source_counts],
        show=[ShowCount(kind=k, count=kind_counts[k]) for k in SHOW_KINDS],
    ))


@app.route("/api/histogram", methods=["POST"])
def histogram() -> Response:
    """The chart: matching entries per time span over the window in force, or the whole timeline."""
    body = parse_request_body(HistogramRequest)
    store = load(DATA_DIR)
    buckets = max(1, min(body.buckets, 400))
    sinces = [f.since for f in body.filters if f.since]
    untils = [f.until for f in body.filters if f.until]
    start = max((_parse(s) for s in sinces), default=_parse(store.entries[0]["ts"]))
    end = min((_parse(u) for u in untils), default=_parse(store.entries[-1]["ts"]) + timedelta(seconds=1))
    if end <= start:
        end = start + timedelta(minutes=1)
    width = (end - start) / buckets
    bins = [{"total": 0, "problems": 0, "changes": 0} for _ in range(buckets)]
    for e in store.matching(body.filters):
        i = int((_parse(e["ts"]) - start) / width)
        if 0 <= i < buckets:
            bins[i]["total"] += 1
            bins[i]["problems"] += (e["level"] or "").upper() in PROBLEM_LEVELS
            bins[i]["changes"] += e["category"] == "change"
    return model_response(HistogramResponse(
        start=_iso(start), end=_iso(end),
        bins=[Bin(start=_iso(start + width * i), **b) for i, b in enumerate(bins)],
    ))


def _parse(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@app.route("/api/ask", methods=["POST"])
def ask() -> Response:
    """Translate a plain-language question into an exact filter; the timeline, not the assistant, finds the entries."""
    body = parse_request_body(AskRequest)
    if not body.question.strip():
        return error_response("Type a question first", 400)
    try:
        answer = translate(body.question, load(DATA_DIR), DATA_DIR)
    except (ClaudeCLIError, ValueError) as exc:
        return error_response(f"Couldn't turn that into a filter: {exc}", 502)
    return model_response(AskResponse(question=body.question, filter=LogFilter(**answer["filter"]),
                                      readback=answer["readback"], unsure=answer["unsure"], dropped=answer["dropped"],
                                      model=answer["model"], cached=answer["cached"]))


@app.route("/api/entries/<int:seq>")
def entry_detail(seq: int) -> Response:
    """One entry with its original record, untouched; a withheld entry's record is not sent."""
    store = load(DATA_DIR)
    if not 0 <= seq < len(store.entries):
        return error_response("No such entry", 404)
    e = store.entries[seq]
    raw = "" if e["withheld"] else store.raw(seq).get("raw", "")
    return model_response(EntryDetail(**_entry(e).model_dump(), raw=raw))


@app.route("/_csp-report", methods=["POST"])
def content_security_policy_report() -> Response:
    """Where the browser reports what the page's security policy blocked."""
    body = request.get_json(force=True, silent=True)
    report = body.get("csp-report") if isinstance(body, dict) else None
    if not isinstance(report, dict):
        return Response(status=204)
    blocked, page, source, directive, line, sample = (
        str(report.get(key, ""))[:500]
        for key in ("blocked-uri", "document-uri", "source-file", "effective-directive", "line-number", "script-sample")
    )
    # A block caused by a browser extension is the policy doing its job and is not logged.
    if blocked.startswith(BROWSER_EXTENSION_SCHEMES) or source.startswith(BROWSER_EXTENSION_SCHEMES):
        return Response(status=204)
    # An inline script or style is reported as "inline": say where it is and how it starts instead.
    where = f" at {source}:{line}" if source and line else ""
    starting = f" starting {sample!r}" if sample else ""
    remedy = (
        "add its inline_script_source to CONTENT_SECURITY_POLICY if the page needs it"
        if blocked == "inline"
        else "add its origin to CONTENT_SECURITY_POLICY if the page needs it"
    )
    logger.error(
        "Content-Security-Policy blocked {!r} on {!r} ({}){}{}; {}", blocked, page, directive, where, starting, remedy
    )
    return Response(status=204)


@app.route("/_static/<basename>")
def shell_module(basename: str) -> Response:
    """One of the two browser-side modules the workspace shell builds and every app serves from its own origin."""
    # The two shell-built modules and nothing else: a name that is not one of
    # them is a 404, so this route can never read outside that directory.
    if basename not in SHELL_STATIC_MODULE_NAMES:
        abort(404)
    module_path = SHELL_STATIC_MODULES_DIR / basename
    if not module_path.is_file():
        abort(404)
    # Flask resolves a relative path against the app's own directory, not the cwd.
    return send_file(module_path.absolute(), mimetype="text/javascript")


@app.route("/health")
def health() -> Response:
    """Whether the app is up."""
    return model_response(HealthResponse(status="ok"))


def main() -> None:
    setup_logging()
    # Load (and on first start, build) the sample in the background so the app answers at once;
    # requests that need it wait for it.
    threading.Thread(target=load, args=(DATA_DIR,), daemon=True).start()
    run_simple(
        "127.0.0.1", PORT, app, threaded=True, use_reloader=False, use_debugger=False
    )


if __name__ == "__main__":
    main()
