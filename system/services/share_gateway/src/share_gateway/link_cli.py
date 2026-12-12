"""``link-sharing``: open or close one app to anyone holding its link, behind a safety review, and watch what is open.

The per-app control of the link-only setting (``share_grants.set_link_only_in_file``: a ``"*"`` in the app's own
``email_domains``). Opening needs the app to be link-shareable (not ``internal``, ``system`` or ``critical``) and a
safety review (``link_safety.py``, written by the ``share-app-by-link`` skill) that still matches the app's code and
whose warning the owner said yes to; ``enable`` prints that warning and records the yes. Closing is always allowed
and immediate. ``monitor`` is the daily check over the apps open by link, run by the ``link-sharing-monitor`` routine.

Like ``agent-access``, the CLI trusts whoever reached the workspace with exec: ``--confirm``, ``--accept-high-risk``
and ``--by`` are what the caller asserts (the agent that showed the owner the warning and heard their yes), and every
change is recorded as a ``link_enabled`` / ``link_disabled`` event (``link_events.py``) and a log line.

With ``--json`` a refusal or a misconfiguration is one JSON object on stderr, ``{"error": <message>, "kind": "refused"
| "misconfigured" | "unsent"}``, with exit code 2, 3 or 4; without it the message is a ``link-sharing: ...`` line.

    link-sharing list [--json]
    link-sharing scan <app> [--json]
    link-sharing enable <app> --confirm [--accept-high-risk] [--by <who>] [--json]
    link-sharing disable <app> [--by <who>] [--json]
    link-sharing monitor [--notify] [--json]
"""

import argparse
import json
import os
import sys
import tomllib
from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final
from typing import cast

from routines.notifications import GatewayNotifier
from routines.primitives import RoutineId
from share_grants.agent_grants import utc_now
from share_grants.grants import Grants
from share_grants.grants import GrantsError
from share_grants.grants import LINK_SHARING_EXCLUDING_FLAGS
from share_grants.grants import load_grants
from share_grants.grants import set_link_only_in_file
from share_grants.grants import write_text_atomic

from share_gateway import materials as materials_module
from share_gateway.caddyfile import APPS_TOML_PATH
from share_gateway.caddyfile import RegisteredApp
from share_gateway.caddyfile import read_registered_apps
from share_gateway.link_events import LINK_DISABLED
from share_gateway.link_events import LINK_ENABLED
from share_gateway.link_events import admission_event_paths
from share_gateway.link_events import events_dir_from_environ
from share_gateway.link_events import read_link_admissions
from share_gateway.link_events import write_link_event
from share_gateway.link_safety import DEFAULT_MONITOR_STATE_PATH
from share_gateway.link_safety import DEFAULT_REVIEWS_DIR
from share_gateway.link_safety import Finding
from share_gateway.link_safety import LinkSafetyError
from share_gateway.link_safety import MonitorState
from share_gateway.link_safety import ReviewRecord
from share_gateway.link_safety import ScanResult
from share_gateway.link_safety import current_fingerprint
from share_gateway.link_safety import load_monitor_state
from share_gateway.link_safety import load_review
from share_gateway.link_safety import monitor_findings
from share_gateway.link_safety import record_owner_confirmation
from share_gateway.link_safety import save_monitor_state
from share_gateway.link_safety import scan
from share_gateway.link_safety import status_of
from share_gateway.link_safety import warning_text
from share_gateway.log import log

SKILL_PATH: Final[str] = ".agents/skills/share-app-by-link/SKILL.md"
# The daily routine that runs ``monitor --notify``; a notification lands on its page in the Routines app.
MONITOR_ROUTINE_ID: Final[str] = "link-sharing-monitor"
NOTIFICATION_TITLE: Final[str] = "Link sharing check"

_EXIT_REFUSED: Final[int] = 2
_EXIT_MISCONFIGURED: Final[int] = 3
_EXIT_UNSENT: Final[int] = 4
_EXIT_CODE_BY_KIND: Final[Mapping[str, int]] = {
    "refused": _EXIT_REFUSED,
    "misconfigured": _EXIT_MISCONFIGURED,
    "unsent": _EXIT_UNSENT,
}
# Posts one notification to the owner (title, message) and answers whether it went out.
Notify = Callable[[str, str], bool]


def _notify_through_routines_feed(title: str, message: str) -> bool:
    """The routines runner's own way to tell the owner: the Imbue Studio feed, landing on the routine's page."""
    routine_id = RoutineId(os.environ.get("ROUTINES_ROUTINE_ID") or MONITOR_ROUTINE_ID)
    return GatewayNotifier(environ=dict(os.environ)).notify(routine_id, title, message)


def _write_line(text: str, is_error: bool = False) -> None:
    """The CLI's one output seam: results to stdout, refusals to stderr."""
    stream = sys.stderr if is_error else sys.stdout
    stream.write(text + "\n")
    stream.flush()


def _emit(payload: Mapping[str, object], text: str, is_json: bool) -> None:
    _write_line(json.dumps(payload, indent=2) if is_json else text)


def _fail(args: argparse.Namespace, message: str, kind: str) -> int:
    if args.json:
        _write_line(json.dumps({"error": message, "kind": kind}), is_error=True)
    else:
        _write_line(f"link-sharing: {message}", is_error=True)
    return _EXIT_CODE_BY_KIND[kind]


def _app_rows() -> dict[str, dict[str, object]]:
    """The apps.toml rows by name (for display names and flags); empty when the registry is unreadable."""
    try:
        raw = tomllib.loads(APPS_TOML_PATH.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    rows = raw.get("apps", [])
    if not isinstance(rows, list):
        return {}
    return {row["name"]: row for row in rows if isinstance(row, dict) and isinstance(row.get("name"), str)}


def _display_name(app_name: str, rows: Mapping[str, Mapping[str, object]]) -> str:
    display_name = rows.get(app_name, {}).get("display_name")
    return display_name if isinstance(display_name, str) and display_name else app_name


def _excluding_flags(app: RegisteredApp, rows: Mapping[str, Mapping[str, object]]) -> list[str]:
    """The registry flags that keep the app from being opened by link (empty when it can be)."""
    if app.is_grantable and app.is_link_shareable:
        return []
    row = rows.get(app.name, {})
    flags = [flag for flag in LINK_SHARING_EXCLUDING_FLAGS if row.get(flag, False) is not False]
    if not app.is_grantable and "internal" not in flags:
        flags.insert(0, "internal")
    return flags or ["internal"]


def _not_shareable_because(app: RegisteredApp, rows: Mapping[str, Mapping[str, object]]) -> str:
    """Why the app can never be opened by link, in plain words; '' when it can."""
    flags = _excluding_flags(app, rows)
    if not flags:
        return ""
    return f"it is a workspace {'/'.join(flags)} app, which would let a stranger into the workspace itself"


def _load_grants_if_present() -> Grants | None:
    """The grants document, or None when the file does not exist. Raises GrantsError when it is malformed."""
    if not materials_module.GRANTS_FILE.exists():
        return None
    return load_grants(materials_module.GRANTS_FILE)


def _wildcard_service_names() -> frozenset[str]:
    grants = _load_grants_if_present()
    return frozenset() if grants is None else grants.link_open_app_names()


def _is_published() -> bool:
    return materials_module.MATERIALS_FILE.exists()


def _share_url(app: RegisteredApp) -> str | None:
    """The app's address on the domain the workspace was last shared under (as the shell's ``share_url``)."""
    try:
        domain = materials_module.SHARE_DOMAIN_FILE.read_text().strip()
    except OSError:
        return None
    return f"https://{app.label}.{domain}/" if domain and app.label else None


def _load_review_or_none(app_name: str) -> tuple[ReviewRecord | None, str]:
    """The app's review and '' , or None and why it could not be read ('' when it simply has none)."""
    try:
        return load_review(app_name, DEFAULT_REVIEWS_DIR), ""
    except LinkSafetyError as exc:
        return None, str(exc)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat().replace("+00:00", "Z")


def _caller(args: argparse.Namespace) -> str:
    return args.by or os.environ.get("MNGR_AGENT_ID") or "cli"


def _record_change(event_type: str, fields: Mapping[str, object]) -> None:
    write_link_event(events_dir_from_environ(os.environ), event_type, {**fields, "via": "cli"})


# --- list ----------------------------------------------------------------------------------------------------------


def _describe_app(
    app: RegisteredApp, rows: Mapping[str, Mapping[str, object]], wildcards: frozenset[str], now: datetime
) -> dict[str, object]:
    is_shareable = app.is_grantable and app.is_link_shareable
    review, review_error = _load_review_or_none(app.name)
    status = "missing"
    if review is not None:
        status = status_of(review, current_fingerprint(app.name, apps_toml_path=APPS_TOML_PATH))
    return {
        "app": app.name,
        "display_name": _display_name(app.name, rows),
        "is_link_shareable": is_shareable,
        "not_shareable_because": _not_shareable_because(app, rows),
        "excluding_flags": _excluding_flags(app, rows),
        "is_link_open": is_shareable and app.name in wildcards,
        "has_inert_link_setting": not is_shareable and app.name in wildcards,
        "risk": None if review is None else review.risk,
        "reviewed_at": None if review is None else _iso(review.reviewed_at),
        "review_age_days": None if review is None else (now - review.reviewed_at).days,
        "review_status": status,
        "review_error": review_error,
        "is_owner_confirmed": review is not None and review.is_owner_confirmed,
        "owner_confirmed_at": None if review is None else _iso(review.owner_confirmed_at),
        "share_url": _share_url(app),
    }


def _list_line(entry: Mapping[str, object]) -> str:
    name = f"{entry['app']}"
    if not entry["is_link_shareable"]:
        inert = "  (has a link setting that does nothing)" if entry["has_inert_link_setting"] else ""
        flags = "/".join(str(flag) for flag in cast(list[object], entry["excluding_flags"]))
        return f"  {name:<28} cannot be shared by link ({flags}){inert}"
    state = "OPEN BY LINK" if entry["is_link_open"] else "closed"
    if entry["review_status"] == "missing":
        review = "no safety review" + (" (its review file is unreadable)" if entry["review_error"] else "")
    else:
        confirmed = "owner said yes" if entry["is_owner_confirmed"] else "owner has not said yes"
        review = (
            f"{entry['risk']} risk, reviewed {entry['review_age_days']} days ago, "
            f"{entry['review_status']}, {confirmed}"
        )
    return f"  {name:<28} {state:<13} {review}"


def _command_list(args: argparse.Namespace) -> int:
    try:
        wildcards = _wildcard_service_names()
    except GrantsError as exc:
        return _fail(args, f"the sharing settings file is malformed: {exc}", "misconfigured")
    apps = sorted(read_registered_apps(APPS_TOML_PATH), key=lambda app: app.name)
    rows = _app_rows()
    now = utc_now()
    described = [_describe_app(app, rows, wildcards, now) for app in apps]
    registered = {app.name for app in apps}
    unregistered = sorted(wildcards - registered)
    shareable = [entry for entry in described if entry["is_link_shareable"]]
    others = [entry for entry in described if not entry["is_link_shareable"]]
    lines = [
        f"The workspace is {'shared' if _is_published() else 'not shared'} right now"
        + ("." if _is_published() else "; no link reaches anyone until sharing is on in Imbue Studio."),
        "",
        "Apps that can be shared by link:",
        *([_list_line(entry) for entry in shareable] or ["  (none)"]),
        "",
        "Apps that can never be shared by link (the workspace's own internal, system or critical apps):",
        *([_list_line(entry) for entry in others] or ["  (none)"]),
    ]
    if unregistered:
        lines.extend(
            ["", f"Link settings for apps that are not registered (they open nothing): {', '.join(unregistered)}"]
        )
    _emit(
        {"is_published": _is_published(), "apps": described, "unregistered_link_settings": unregistered},
        "\n".join(lines),
        args.json,
    )
    return 0


# --- scan ----------------------------------------------------------------------------------------------------------


def _command_scan(args: argparse.Namespace) -> int:
    if args.app not in {app.name for app in read_registered_apps(APPS_TOML_PATH)}:
        return _fail(args, f"no registered app is named {args.app!r}", "refused")
    result = scan(args.app, apps_toml_path=APPS_TOML_PATH)
    _emit(result.to_json(), result.describe(), args.json)
    return 0


# --- enable / disable ----------------------------------------------------------------------------------------------


def _review_first(app_name: str, why: str) -> str:
    return (
        f"{app_name} {why}. Run the share-app-by-link skill ({SKILL_PATH}) for {app_name}: it reviews the app, "
        "shows the owner the warning and asks for their yes before the link is opened"
    )


def _command_enable(args: argparse.Namespace) -> int:
    apps_by_name = {app.name: app for app in read_registered_apps(APPS_TOML_PATH)}
    app = apps_by_name.get(args.app)
    if app is None:
        return _fail(args, f"no registered app is named {args.app!r}", "refused")
    rows = _app_rows()
    because = _not_shareable_because(app, rows)
    if because:
        return _fail(args, f"{args.app} can never be shared by link: {because}", "refused")
    if not args.confirm:
        return _fail(
            args, "pass --confirm, and only after the owner said yes to the warning the review produced", "refused"
        )
    review, review_error = _load_review_or_none(args.app)
    if review is None:
        why = f"has an unreadable safety review ({review_error})" if review_error else "has no safety review"
        return _fail(args, _review_first(args.app, why), "refused")
    fingerprint = current_fingerprint(args.app, apps_toml_path=APPS_TOML_PATH)
    if fingerprint == "none":
        return _fail(
            args,
            _review_first(args.app, "has no source tree that can be fingerprinted"),
            "refused",
        )
    if status_of(review, fingerprint) != "fresh":
        return _fail(args, _review_first(args.app, "changed since its safety review"), "refused")
    display_name = _display_name(args.app, rows)
    warning = warning_text(review, display_name)
    if review.risk == "high" and not args.accept_high_risk:
        if not args.json:
            _write_line(warning)
        return _fail(
            args,
            f"{args.app} was reviewed as high risk; pass --accept-high-risk only when the owner accepted that risk "
            "in words after seeing this warning",
            "refused",
        )
    now = utc_now()
    try:
        confirmed = record_owner_confirmation(args.app, review.risk, fingerprint, now, DEFAULT_REVIEWS_DIR)
    except LinkSafetyError as exc:
        return _fail(args, _review_first(args.app, f"could not be confirmed ({exc})"), "refused")
    try:
        is_changed = set_link_only_in_file(materials_module.GRANTS_FILE, args.app, True)
    except GrantsError as exc:
        return _fail(args, f"the sharing settings file is malformed, so nothing was opened: {exc}", "misconfigured")
    by = _caller(args)
    log(
        f"link-sharing: opened {args.app} to anyone with its link ({confirmed.risk} risk, reviewed "
        f"{_iso(confirmed.reviewed_at)}, confirmed {_iso(now)}) by {by}"
        + ("" if is_changed else "; it was already open")
    )
    _record_change(
        LINK_ENABLED,
        {
            "app": args.app,
            "by": by,
            "risk": confirmed.risk,
            "code_fingerprint": confirmed.code_fingerprint,
            "reviewed_at": _iso(confirmed.reviewed_at),
            "changed": is_changed,
        },
    )
    share_url = _share_url(app)
    is_published = _is_published()
    if share_url is None:
        where = (
            f"The workspace has never been shared, so {display_name} has no link yet: turn on sharing in Imbue "
            f"Studio's Share panel, then its link is the `link` of {args.app} in `uv run --no-sync workspace-layout list`."
        )
    elif not is_published:
        where = (
            f"Its link is {share_url} -- but the workspace is not shared right now, so it reaches nobody until "
            "sharing is turned on in Imbue Studio's Share panel."
        )
    else:
        where = f"Its link is {share_url}"
    summary = (
        f"{display_name} is {'now' if is_changed else 'already'} open to anyone with its link "
        f"({confirmed.risk} risk; the owner's yes is recorded). {where}\n"
        f"To close it: uv run --no-sync link-sharing disable {args.app}"
    )
    _emit(
        {
            "app": args.app,
            "is_link_open": True,
            "changed": is_changed,
            "risk": confirmed.risk,
            "owner_confirmed_at": _iso(now),
            "share_url": share_url,
            "is_published": is_published,
            "warning": warning,
        },
        f"{warning}\n\n{summary}",
        args.json,
    )
    return 0


def _command_disable(args: argparse.Namespace) -> int:
    try:
        is_changed = set_link_only_in_file(materials_module.GRANTS_FILE, args.app, False)
    except GrantsError as exc:
        return _fail(args, f"the sharing settings file is malformed, so nothing was changed: {exc}", "misconfigured")
    by = _caller(args)
    if is_changed:
        review, _ = _load_review_or_none(args.app)
        risk = None if review is None else review.risk
        log(f"link-sharing: closed {args.app}'s link (risk {risk or 'unreviewed'}) by {by}")
        _record_change(LINK_DISABLED, {"app": args.app, "by": by, "risk": risk, "changed": True})
        text = (
            f"{args.app} is no longer open by link: everyone who came in by its link is refused from their next "
            "request. People named in its sharing settings keep their access."
        )
    else:
        text = f"{args.app} was not open by link; nothing changed."
    _emit({"app": args.app, "is_link_open": False, "changed": is_changed}, text, args.json)
    return 0


# --- monitor -------------------------------------------------------------------------------------------------------

_FOOTER: Final[str] = (
    "To check an app again, ask me to share it by link again. To close one now, ask me to stop sharing it by link "
    "(or use its window menu)."
)


def _finding_json(finding: Finding) -> dict[str, object]:
    return {
        "app": finding.app,
        "kind": finding.kind,
        "message": finding.message,
        "key": finding.key,
        "is_repeat": finding.is_repeat,
    }


def _write_routine_result(summary: str) -> None:
    """Leave the run's one-line summary for the Routines app when running as a routine."""
    run_dir = os.environ.get("ROUTINES_RUN_DIR", "")
    if run_dir:
        write_text_atomic(Path(run_dir) / "result.json", json.dumps({"summary": summary}) + "\n", 0o600)


def _notification_text(findings: Sequence[Finding], rows: Mapping[str, Mapping[str, object]]) -> str:
    lines = [finding.message for finding in findings]
    names = sorted({_display_name(finding.app, rows) for finding in findings})
    lines.append(
        f"To check {' or '.join(names)} again, ask me to share {'it' if len(names) == 1 else 'that app'} by link "
        f"again. To close {'it' if len(names) == 1 else 'one'} now, ask me to stop sharing it by link."
    )
    return "\n".join(lines)


def _command_monitor(args: argparse.Namespace, notify: Notify) -> int:
    try:
        wildcards = _wildcard_service_names()
    except GrantsError as exc:
        return _fail(args, f"the sharing settings file is malformed: {exc}", "misconfigured")
    apps = read_registered_apps(APPS_TOML_PATH)
    shareable = {app.name for app in apps if app.is_grantable and app.is_link_shareable}
    link_open = sorted(wildcards & shareable)
    reviews: dict[str, ReviewRecord | None] = {}
    scans: dict[str, ScanResult] = {}
    for app_name in link_open:
        reviews[app_name], _ = _load_review_or_none(app_name)
        scans[app_name] = scan(app_name, apps_toml_path=APPS_TOML_PATH)
    admissions = read_link_admissions(admission_event_paths(os.environ), now=utc_now())
    try:
        last_seen = load_monitor_state(DEFAULT_MONITOR_STATE_PATH)
    except LinkSafetyError as exc:
        log(f"link-sharing: starting the monitor afresh, its state was unreadable: {exc}")
        last_seen = MonitorState(None, ())
    findings, next_state = monitor_findings(link_open, reviews, scans, admissions, last_seen)
    new_findings = [finding for finding in findings if not finding.is_repeat]
    rows = _app_rows()

    notification: dict[str, object] = {"attempted": False, "sent": False}
    if args.notify and new_findings:
        notification["attempted"] = True
        notification["sent"] = notify(NOTIFICATION_TITLE, _notification_text(new_findings, rows))
    if notification["attempted"] and not notification["sent"]:
        # The findings stay unreported, so the next run tries again.
        summary = f"{len(new_findings)} new finding(s); the notification did not go out"
    else:
        # Only a run that tells the owner moves the monitor on; a look from a chat ("what's shared by link?")
        # leaves everything new for the daily routine to report.
        if args.notify:
            save_monitor_state(next_state, DEFAULT_MONITOR_STATE_PATH)
        if not link_open:
            summary = "No app is open by link."
        elif new_findings:
            summary = f"{len(link_open)} app(s) open by link; {len(new_findings)} new finding(s)."
        else:
            summary = f"{len(link_open)} app(s) open by link; nothing new."
    _write_routine_result(summary)

    lines = [summary]
    if link_open:
        lines.append(f"Open by link: {', '.join(_display_name(name, rows) for name in link_open)}.")
    for finding in findings:
        lines.append(f"- {'(already reported) ' if finding.is_repeat else ''}{finding.message}")
    if findings:
        lines.append(_FOOTER)
    _emit(
        {
            "link_open_apps": link_open,
            "findings": [_finding_json(finding) for finding in findings],
            "notification": notification,
            "summary": summary,
        },
        "\n".join(lines),
        args.json,
    )
    if notification["attempted"] and not notification["sent"]:
        return _fail(args, "the notification to the owner did not go out; the next run tries again", "unsent")
    return 0


# --- the parser ----------------------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="link-sharing",
        description="Open or close one app to anyone with its link, behind a safety review; watch what is open.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    listing = subparsers.add_parser("list", help="Every app: can it be shared by link, is it open, its review.")
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(handler=_command_list)

    scanning = subparsers.add_parser("scan", help="Print the safety scan's signals for one app.")
    scanning.add_argument("app")
    scanning.add_argument("--json", action="store_true")
    scanning.set_defaults(handler=_command_scan)

    enabling = subparsers.add_parser(
        "enable", help="Open one app to anyone with its link, after its review and the owner's yes."
    )
    enabling.add_argument("app")
    enabling.add_argument(
        "--confirm", action="store_true", help="The owner said yes to the warning this app's review produced."
    )
    enabling.add_argument(
        "--accept-high-risk", action="store_true", help="The owner accepted a high-risk review in words."
    )
    enabling.add_argument("--by", default="", help="Who is opening it (default: this agent's id).")
    enabling.add_argument("--json", action="store_true")
    enabling.set_defaults(handler=_command_enable)

    disabling = subparsers.add_parser("disable", help="Close one app's link now (always allowed).")
    disabling.add_argument("app")
    disabling.add_argument("--by", default="", help="Who is closing it (default: this agent's id).")
    disabling.add_argument("--json", action="store_true")
    disabling.set_defaults(handler=_command_disable)

    monitoring = subparsers.add_parser("monitor", help="Check the apps open by link and report what changed.")
    monitoring.add_argument(
        "--notify", action="store_true", help="Tell the owner through the Imbue Studio feed about anything new."
    )
    monitoring.add_argument("--json", action="store_true")
    return parser


def run(argv: Sequence[str], notify: Notify = _notify_through_routines_feed) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "monitor":
        # The one command that reaches outside the workspace; the seam lets tests record it.
        return _command_monitor(args, notify)
    return int(args.handler(args))


def main() -> None:
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
