"""Link-sharing safety: the scan, the review record, the monitor and the owner's warning.

Opening an app to anyone with its link is only as safe as the app's own code,
and code alone cannot say whether an app exposes the owner's personal
information. So an app's link opens only after a **safety review**: this
module's deterministic ``scan`` seeds it with signals (each carrying the
``file:line`` evidence a reviewer checks), an agent judges the risk against
``.agents/shared/references/link-sharing-safety.md``, writes a ``ReviewRecord``,
shows the owner ``warning_text`` and records the owner's explicit yes with
``record_owner_confirmation``.

A review is tied to the code it judged through ``code_fingerprint``: a content
hash of the app's source tree, so any change to the code makes the review
``stale`` (``status_of``). ``monitor_findings`` is the pure core of the
daily check over link-open apps (missing, stale or unconfirmed reviews, signals
newly worse than at review time, new link visitors); the ``link-sharing`` CLI
and its routine do the I/O around it.

Everything here reads; nothing here opens or closes a link.
"""

import ast
import hashlib
import json
import re
import subprocess
import tomllib
from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final
from typing import Literal
from typing import cast

from share_grants.grants import write_text_atomic
from share_grants.json_values import is_json_object

from share_gateway.caddyfile import APPS_TOML_PATH
from share_gateway.caddyfile import parse_registered_apps

Risk = Literal["low", "medium", "high"]
RISKS: Final[tuple[Risk, ...]] = ("low", "medium", "high")
ReviewStatus = Literal["fresh", "stale", "missing"]

# Relative to the repo root, like every other workspace path (AGENTS.md: cwd = repo root).
DEFAULT_REPO_ROOT: Final[Path] = Path(".")
# Not rebuildable (an agent's judgement and the owner's yes), so under data/system, not data/.state.
DEFAULT_REVIEWS_DIR: Final[Path] = Path("data/system/link_sharing/reviews")
DEFAULT_MONITOR_STATE_PATH: Final[Path] = Path("data/.state/link_sharing/monitor.json")
SUPERVISORD_CONF_DIR: Final[Path] = Path("system/supervisord.conf.d")
APPS_DIR: Final[Path] = Path("system/apps")
PER_PERSON_SANDBOX_RUNBOOK: Final[str] = ".agents/shared/references/per-person-sandbox.md"

_MAX_EVIDENCE_PER_SIGNAL: Final[int] = 10
_MAX_SCANNED_FILE_BYTES: Final[int] = 512 * 1024
_MAX_EVIDENCE_TEXT: Final[int] = 160
# Server-side code a visitor's request can reach; html/css and docs are left out (they mention services, not use them).
_CODE_SUFFIXES: Final[frozenset[str]] = frozenset({".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".sh"})
# Directories skipped when the tree is walked without git (git's own ignore rules cover them otherwise).
_SKIPPED_DIR_NAMES: Final[frozenset[str]] = frozenset(
    {".venv", "node_modules", "__pycache__", ".git", "data", ".pytest_cache", ".uv-cache", ".sandbox-tmp"}
)
# Files under these directories run in the visitor's browser, not the app: they hold no keys and reach no accounts.
_BROWSER_DIR_NAMES: Final[frozenset[str]] = frozenset({"assets", "static", "public", "templates"})
_WRITE_METHODS: Final[frozenset[str]] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# How far after a non-Python route line its handler is assumed to run, for the identity check.
_NON_PYTHON_HANDLER_LINES: Final[int] = 40


class LinkSafetyError(ValueError):
    """A review record or monitor state is malformed, or a confirmation cannot be recorded."""


# --- signals ---------------------------------------------------------------------------------------------------

# Concerns raise the risk; mitigations lower it. Each kind has one plain-English title.
READS_CONNECTED_ACCOUNTS: Final[str] = "reads_connected_accounts"
READS_OUTSIDE_OWN_DATA: Final[str] = "reads_outside_own_data"
USES_OWNER_SECRETS: Final[str] = "uses_owner_secrets"
SENDS_MESSAGES: Final[str] = "sends_messages"
WRITES_CALENDAR: Final[str] = "writes_calendar"
TAKES_PAYMENTS: Final[str] = "takes_payments"
RUNS_COMMANDS: Final[str] = "runs_commands"
SPENDS_ON_AI: Final[str] = "spends_on_ai"
WRITE_ROUTES_WITHOUT_IDENTITY_CHECK: Final[str] = "write_routes_without_identity_check"
SOURCE_NOT_FOUND: Final[str] = "source_not_found"
READS_IDENTITY: Final[str] = "reads_identity"
OWNER_CHECKS: Final[str] = "owner_checks"
USES_PERSON_SANDBOX: Final[str] = "uses_person_sandbox"
ENCRYPTS_DATA: Final[str] = "encrypts_data"
SPEND_CAP: Final[str] = "spend_cap"

SIGNAL_TITLES: Final[Mapping[str, str]] = {
    READS_CONNECTED_ACCOUNTS: "Reads the owner's connected accounts (email, calendar, messages, ...)",
    READS_OUTSIDE_OWN_DATA: "Reads files outside its own data folder",
    USES_OWNER_SECRETS: "Runs with the owner's secret keys",
    SENDS_MESSAGES: "May send email or messages",
    WRITES_CALENDAR: "May change calendars",
    TAKES_PAYMENTS: "Handles payments",
    RUNS_COMMANDS: "Runs commands or programs",
    SPENDS_ON_AI: "Calls paid AI services",
    WRITE_ROUTES_WITHOUT_IDENTITY_CHECK: "Changes things on request without looking at who is asking",
    SOURCE_NOT_FOUND: "The app's code was not found in the workspace (it may run code from elsewhere), so it went unchecked",
    READS_IDENTITY: "Reads who each visitor is (X-Imbue-Identity)",
    OWNER_CHECKS: "Has owner-only checks",
    USES_PERSON_SANDBOX: "Uses the shared per-person sandbox",
    ENCRYPTS_DATA: "Encrypts what it stores (the per-person vault pattern)",
    SPEND_CAP: "Mentions a spending or rate limit",
}
CONCERN_KINDS: Final[frozenset[str]] = frozenset(
    {
        READS_CONNECTED_ACCOUNTS,
        READS_OUTSIDE_OWN_DATA,
        USES_OWNER_SECRETS,
        SENDS_MESSAGES,
        WRITES_CALENDAR,
        TAKES_PAYMENTS,
        RUNS_COMMANDS,
        SPENDS_ON_AI,
        WRITE_ROUTES_WITHOUT_IDENTITY_CHECK,
        SOURCE_NOT_FOUND,
    }
)
MITIGATION_KINDS: Final[frozenset[str]] = frozenset(
    {READS_IDENTITY, OWNER_CHECKS, USES_PERSON_SANDBOX, ENCRYPTS_DATA, SPEND_CAP}
)

# One (label, pattern) per thing a line can show; the label is kept with the evidence so a reviewer sees why it matched.
_Patterns = tuple[tuple[str, re.Pattern[str]], ...]
_LINE_PATTERNS: Final[Mapping[str, _Patterns]] = {
    READS_CONNECTED_ACCOUNTS: (
        ("latchkey", re.compile(r"\blatchkey\b", re.IGNORECASE)),
        ("Google Workspace CLI", re.compile(r"\bgws\b")),
        ("Google APIs", re.compile(r"googleapis\.com|googleapiclient|google\.oauth2", re.IGNORECASE)),
        ("Gmail", re.compile(r"\bgmail\b(?!\.com)", re.IGNORECASE)),
        ("iMessage", re.compile(r"chat\.db|\bimessage\b", re.IGNORECASE)),
        ("Beeper", re.compile(r"\bbeeper\b", re.IGNORECASE)),
        ("WhatsApp/Signal/Telegram", re.compile(r"whatsapp|signal-cli|\btelegram\b", re.IGNORECASE)),
        ("Slack", re.compile(r"\bslack\b|slack_sdk", re.IGNORECASE)),
        ("Contacts", re.compile(r"AddressBook|\bCNContact|contacts\.google|people\.googleapis")),
        ("Notion/Linear/GitHub", re.compile(r"api\.notion\.com|api\.linear\.app|api\.github\.com")),
    ),
    READS_OUTSIDE_OWN_DATA: (
        ("workspace data", re.compile(r"data/(uploads|memories|guidance|\.state|\.tickets|\.tasks)\b")),
        ("home folder", re.compile(r"Path\.home\(\)|expanduser\(|/home/user/(?!workspace)|/Users/\w")),
    ),
    USES_OWNER_SECRETS: (("secret store", re.compile(r"data/\.secrets|with_secrets")),),
    SENDS_MESSAGES: (
        (
            "sends mail or messages",
            re.compile(
                r"smtplib|sendmail|send_?message|send_?email|send_?mail|messages\(\)\.send|chat\.postMessage"
                r"|gmail\W.*\bsend\b|\+send\b",
                re.IGNORECASE,
            ),
        ),
    ),
    WRITES_CALENDAR: (
        (
            "calendar write",
            re.compile(
                r"events\(\)\.(insert|patch|update|delete|quickAdd)|calendar\W.*\b(insert|patch|quickadd|delete)\b"
                r"|create_event|\+insert\b",
                re.IGNORECASE,
            ),
        ),
    ),
    TAKES_PAYMENTS: (
        ("payments", re.compile(r"\bstripe\b|paypal|braintree|checkout\.session|payment_?link", re.IGNORECASE)),
    ),
    RUNS_COMMANDS: (
        ("subprocess", re.compile(r"\bsubprocess\b|child_process|\bexecSync\b|\bpexpect\b")),
        ("shell", re.compile(r"os\.system\s*\(|os\.popen|pty\.spawn")),
        ("ssh", re.compile(r"\bssh\b")),
    ),
    SPENDS_ON_AI: (
        (
            "AI service",
            re.compile(
                r"\banthropic\b|\bopenai\b|openrouter|\bgemini\b|generativelanguage|\bclaude\s+-p\b"
                r"|[\"']claude[\"']\s*,\s*[\"']-p[\"']",
                re.IGNORECASE,
            ),
        ),
    ),
    READS_IDENTITY: (("identity header", re.compile(r"x-imbue-identity|HTTP_X_IMBUE_IDENTITY", re.IGNORECASE)),),
    OWNER_CHECKS: (("owner check", re.compile(r"\bis_owner\b|owner_only|require_owner|ensure_owner|owner_required")),),
    USES_PERSON_SANDBOX: (("person_sandbox", re.compile(r"\bperson_sandbox\b")),),
    ENCRYPTS_DATA: (("encryption", re.compile(r"\bAESGCM\b|\bFernet\b|nacl\.secret|ChaCha20Poly1305")),),
    SPEND_CAP: (
        (
            "limit",
            re.compile(
                r"\bper[_ ]?(day|month|hour)\b|_PER_(DAY|MONTH|HOUR)\b|\b(daily|monthly|hourly)[_ ](cap|limit|budget|quota|max)"
                r"|\bbudget\b|\bquota\b|spend[_ ]?cap|rate[_ ]?limit",
                re.IGNORECASE,
            ),
        ),
    ),
}
_OTHER_APP_DATA = re.compile(r"data/\.apps/([A-Za-z0-9][\w.-]*)")
_IDENTITY_IN_HANDLER = re.compile(r"viewer|owner|identity|principal|current_user|user_id", re.IGNORECASE)
_NON_PYTHON_WRITE_ROUTE = re.compile(r"\b(app|router|server)\.(post|put|patch|delete)\s*\(", re.IGNORECASE)
_SECRET_ENV_FILE = re.compile(r"data/\.secrets/[\w.-]+")
_MANIFEST_ARG = re.compile(r"--manifest\s+(\S+)/app\.toml")
_APPS_PATH_IN_COMMAND = re.compile(r"\bsystem/apps/[\w.-]+")


class Evidence:
    """One line that made a signal fire: where it is, what it says, and which pattern matched."""

    def __init__(self, path: str, line: int, text: str, label: str) -> None:
        self.path = path
        self.line = line
        self.text = text
        self.label = label

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: [{self.label}] {self.text}"

    def to_json(self) -> dict[str, object]:
        return {"path": self.path, "line": self.line, "text": self.text, "label": self.label}

    @classmethod
    def from_json(cls, raw: object) -> "Evidence":
        if not is_json_object(raw):
            raise LinkSafetyError("evidence must be an object")
        return cls(
            path=_str_field(raw, "path"),
            line=_int_field(raw, "line"),
            text=_str_field(raw, "text"),
            label=_str_field(raw, "label"),
        )


class Signal:
    """One kind of thing the scan found, with up to ten pieces of evidence and the full match count."""

    def __init__(self, kind: str, evidence: Sequence[Evidence], count: int, note: str = "") -> None:
        self.kind = kind
        self.title = SIGNAL_TITLES.get(kind, kind)
        self.is_concern = kind in CONCERN_KINDS
        self.evidence = tuple(evidence)
        self.count = count
        self.note = note

    def to_json(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "title": self.title,
            "is_concern": self.is_concern,
            "count": self.count,
            "note": self.note,
            "evidence": [evidence.to_json() for evidence in self.evidence],
        }

    @classmethod
    def from_json(cls, raw: object) -> "Signal":
        if not is_json_object(raw):
            raise LinkSafetyError("signal must be an object")
        evidence = raw.get("evidence", [])
        if not isinstance(evidence, list):
            raise LinkSafetyError("signal evidence must be a list")
        return cls(
            kind=_str_field(raw, "kind"),
            evidence=[Evidence.from_json(item) for item in evidence],
            count=_int_field(raw, "count"),
            note=_optional_str_field(raw, "note") or "",
        )


class ScanResult:
    """What the scan learned about one app: its flags, where its code is, the code's fingerprint, and its signals."""

    def __init__(
        self,
        app: str,
        is_registered: bool,
        flags: Mapping[str, object],
        is_link_shareable: bool,
        program: str | None,
        source_dir: str | None,
        source_dir_found_by: str,
        code_fingerprint: str,
        files_scanned: int,
        signals: Sequence[Signal],
    ) -> None:
        self.app = app
        self.is_registered = is_registered
        self.flags = dict(flags)
        self.is_link_shareable = is_link_shareable
        self.program = program
        self.source_dir = source_dir
        self.source_dir_found_by = source_dir_found_by
        self.code_fingerprint = code_fingerprint
        self.files_scanned = files_scanned
        self.signals = tuple(signals)

    def signal(self, kind: str) -> Signal | None:
        return next((signal for signal in self.signals if signal.kind == kind), None)

    def kinds(self) -> frozenset[str]:
        return frozenset(signal.kind for signal in self.signals)

    def to_json(self) -> dict[str, object]:
        return {
            "app": self.app,
            "is_registered": self.is_registered,
            "flags": self.flags,
            "is_link_shareable": self.is_link_shareable,
            "program": self.program,
            "source_dir": self.source_dir,
            "source_dir_found_by": self.source_dir_found_by,
            "code_fingerprint": self.code_fingerprint,
            "files_scanned": self.files_scanned,
            "signals": [signal.to_json() for signal in self.signals],
        }

    @classmethod
    def from_json(cls, raw: object) -> "ScanResult":
        if not is_json_object(raw):
            raise LinkSafetyError("scan result must be an object")
        flags = raw.get("flags", {})
        signals = raw.get("signals", [])
        if not is_json_object(flags) or not isinstance(signals, list):
            raise LinkSafetyError("scan flags must be an object and signals a list")
        return cls(
            app=_str_field(raw, "app"),
            is_registered=raw.get("is_registered") is True,
            flags=flags,
            is_link_shareable=raw.get("is_link_shareable") is True,
            program=_optional_str_field(raw, "program"),
            source_dir=_optional_str_field(raw, "source_dir"),
            source_dir_found_by=_optional_str_field(raw, "source_dir_found_by") or "",
            code_fingerprint=_str_field(raw, "code_fingerprint"),
            files_scanned=_int_field(raw, "files_scanned"),
            signals=[Signal.from_json(item) for item in signals],
        )

    def describe(self) -> str:
        """A plain-text report for a reviewer: the facts, then each signal with its evidence."""
        lines = [
            f"App: {self.app}",
            f"Registered: {'yes' if self.is_registered else 'no'}; link-shareable: {'yes' if self.is_link_shareable else 'no'}"
            + (f" (flags: {', '.join(f'{key}={value}' for key, value in self.flags.items())})" if self.flags else ""),
            f"Program: {self.program or '-'}",
            f"Source: {self.source_dir or '-'} ({self.source_dir_found_by or 'not found'}); {self.files_scanned} files scanned",
            f"Code fingerprint: {self.code_fingerprint}",
        ]
        for heading, wanted in (("Concerns", True), ("Mitigations", False)):
            chosen = [signal for signal in self.signals if signal.is_concern is wanted]
            lines.append("")
            lines.append(f"{heading}:" if chosen else f"{heading}: none")
            for signal in chosen:
                lines.append(
                    f"- {signal.title} [{signal.kind}] ({signal.count} match{'es' if signal.count != 1 else ''})"
                )
                if signal.note:
                    lines.append(f"    note: {signal.note}")
                lines.extend(f"    {evidence}" for evidence in signal.evidence)
                if signal.count > len(signal.evidence):
                    lines.append(f"    ... and {signal.count - len(signal.evidence)} more")
        return "\n".join(lines)


# --- locating an app ---------------------------------------------------------------------------------------------


def _read_app_rows(apps_toml_text: str) -> list[dict[str, object]]:
    try:
        raw = tomllib.loads(apps_toml_text)
    except tomllib.TOMLDecodeError:
        return []
    rows = raw.get("apps", [])
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _manifest_name(app_toml_path: Path) -> str | None:
    try:
        name = tomllib.loads(app_toml_path.read_text()).get("name")
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return name if isinstance(name, str) else None


def _program_conf(repo_root: Path, program: str) -> tuple[Path, str] | None:
    """The supervisord conf declaring ``[program:<program>]`` and its text: ``<program>.conf`` first, then any."""
    conf_dir = repo_root / SUPERVISORD_CONF_DIR
    header = f"[program:{program}]"
    candidates = [conf_dir / f"{program}.conf", *sorted(conf_dir.glob("*.conf"))] if conf_dir.is_dir() else []
    for path in candidates:
        try:
            text = path.read_text()
        except OSError:
            continue
        if header in text:
            return path, text
    return None


def _locate_source_dir(repo_root: Path, app: str, conf_text: str | None) -> tuple[Path | None, str]:
    """The app's source directory (relative to ``repo_root``) and how it was found.

    In order of trust: the ``--manifest <dir>/app.toml`` the program registers itself with, when that manifest's
    ``name`` is the app; an ``app.toml`` under ``system/apps`` naming the app; a ``system/apps/<dir>`` path in the
    program's command.
    """
    if conf_text is not None:
        for match in _MANIFEST_ARG.finditer(conf_text):
            candidate = Path(match.group(1))
            if _manifest_name(repo_root / candidate / "app.toml") == app:
                return candidate, "the manifest its supervisord program registers"
    apps_dir = repo_root / APPS_DIR
    if apps_dir.is_dir():
        for manifest in sorted([*apps_dir.glob("*/app.toml"), *apps_dir.glob("*/*/app.toml")]):
            if _manifest_name(manifest) == app:
                return manifest.parent.relative_to(repo_root), "an app.toml naming the app"
    if conf_text is not None:
        match = _APPS_PATH_IN_COMMAND.search(conf_text)
        if match is not None and (repo_root / match.group(0)).is_dir():
            return Path(match.group(0)), "a system/apps path in its supervisord command"
    return None, ""


class _AppLocation:
    """An app's apps.toml row, its supervisord program and conf, and its source directory."""

    def __init__(self, app_name: str, repo_root: Path, apps_toml_path: Path) -> None:
        self.toml_path = apps_toml_path if apps_toml_path.is_absolute() else repo_root / apps_toml_path
        try:
            self.apps_toml_text = self.toml_path.read_text()
        except OSError:
            self.apps_toml_text = ""
        self.row = next((row for row in _read_app_rows(self.apps_toml_text) if row.get("name") == app_name), None)
        program = self.row.get("program") if self.row is not None else None
        self.program = program if isinstance(program, str) else None
        self.conf = _program_conf(repo_root, self.program) if self.program is not None else None
        self.source_dir, self.found_by = _locate_source_dir(
            repo_root, app_name, self.conf[1] if self.conf is not None else None
        )


# --- reading the tree --------------------------------------------------------------------------------------------


def _is_test_path(relative: Path) -> bool:
    name = relative.name
    if name.endswith("_test.py") or name.startswith("test_") or name == "conftest.py":
        return True
    if any(part in ("tests", "test", "__tests__") for part in relative.parts[:-1]):
        return True
    return any(name.endswith(suffix) for suffix in (".test.js", ".spec.js", ".test.ts", ".spec.ts"))


def _list_files(repo_root: Path, source_dir: Path) -> list[Path]:
    """Every file of the app the owner's checkout keeps (tracked or not, minus git-ignored), relative to ``repo_root``.

    Uses git so caches, venvs and app data the app's ``.gitignore`` hides are left out; walks the tree when git is
    unavailable or the directory is not in a repository.
    """
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", str(source_dir)],
            cwd=repo_root,
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        listed = None
    if listed is not None:
        return sorted({Path(item) for item in listed.decode().split("\0") if item and (repo_root / item).is_file()})
    found: list[Path] = []
    root = repo_root / source_dir
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in _SKIPPED_DIR_NAMES for part in relative.parts[:-1]) or not path.is_file():
            continue
        found.append(source_dir / relative)
    return found


def _is_browser_side(path: Path, source_dir: Path) -> bool:
    """Whether the file is served to the browser (assets, static, public, templates) rather than run by the app."""
    return any(part in _BROWSER_DIR_NAMES for part in path.relative_to(source_dir).parts[:-1])


def _fingerprinted_files(files: Iterable[Path]) -> list[Path]:
    """The files whose change makes a review stale: everything but tests and prose docs."""
    return [path for path in files if not _is_test_path(path) and path.suffix != ".md"]


def _local_path_dependencies(source_dir: Path, repo_root: Path) -> tuple[Path, ...]:
    """Directories inside the repo that the app's ``[tool.uv.sources]`` declares by path."""
    pyproject_path = repo_root / source_dir / "pyproject.toml"
    try:
        raw = tomllib.loads(pyproject_path.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return ()
    tool = raw.get("tool")
    uv = tool.get("uv") if isinstance(tool, Mapping) else None
    sources = uv.get("sources") if isinstance(uv, Mapping) else None
    if not isinstance(sources, Mapping):
        return ()

    repo_root_resolved = repo_root.resolve()
    dependencies: set[Path] = set()
    for source in sources.values():
        candidates = source if isinstance(source, list) else [source]
        for candidate in candidates:
            path_value = candidate.get("path") if isinstance(candidate, Mapping) else None
            if not isinstance(path_value, str):
                continue
            resolved = (pyproject_path.parent / path_value).resolve()
            try:
                relative = resolved.relative_to(repo_root_resolved)
            except ValueError:
                continue
            if relative != source_dir and resolved.is_dir():
                dependencies.add(relative)
    return tuple(sorted(dependencies))


def code_fingerprint(
    source_dir: Path | None,
    repo_root: Path = DEFAULT_REPO_ROOT,
    launch_conf: tuple[Path, str] | None = None,
) -> str:
    """``sha256:<hex>`` over the app's launch configuration and the path and bytes of every non-test, non-doc file in
    its tree and in each in-repo path dependency declared by ``[tool.uv.sources]``.

    ``launch_conf`` is the supervisord conf that starts the app (``_program_conf``): its command decides which of the
    owner's secret files the process runs with, so a change there makes a review stale exactly as a code change does.

    A content hash rather than git's tree hash: it changes the moment the code on disk changes (committed or not),
    and stays the same when the very code that was reviewed is later committed, so committing never makes a fresh
    review stale. Reading an app's few hundred small files costs well under a second. ``none`` when no source
    directory was found.
    """
    digest = hashlib.sha256()
    if launch_conf is not None:
        conf_path, conf_text = launch_conf
        digest.update(b"conf\0" + conf_path.name.encode() + b"\0" + hashlib.sha256(conf_text.encode()).digest())
    if source_dir is None:
        return f"sha256:{digest.hexdigest()}" if launch_conf is not None else "none"
    for path in _fingerprinted_files(_list_files(repo_root, source_dir)):
        try:
            content = (repo_root / path).read_bytes()
        except OSError:
            continue
        digest.update(path.relative_to(source_dir).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(content).digest())
    for dependency_dir in _local_path_dependencies(source_dir, repo_root):
        digest.update(b"dependency\0" + dependency_dir.as_posix().encode() + b"\0")
        for path in _fingerprinted_files(_list_files(repo_root, dependency_dir)):
            try:
                content = (repo_root / path).read_bytes()
            except OSError:
                continue
            digest.update(path.relative_to(dependency_dir).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(content).digest())
    return f"sha256:{digest.hexdigest()}"


def _is_prose(stripped: str) -> bool:
    """A comment, or an error being raised or caught: it names a service without being a use of it."""
    return stripped.startswith(("#", "//", "/*", "* ", "raise ", "except ", "except(")) or stripped == "*"


def _clip(text: str) -> str:
    stripped = text.strip()
    return stripped if len(stripped) <= _MAX_EVIDENCE_TEXT else stripped[: _MAX_EVIDENCE_TEXT - 3] + "..."


class _Collector:
    """Gathers evidence per signal kind, keeping the first ten and counting all."""

    def __init__(self) -> None:
        self.evidence: dict[str, list[Evidence]] = {}
        self.counts: dict[str, int] = {}
        self.notes: dict[str, str] = {}

    def add(self, kind: str, evidence: Evidence) -> None:
        self.counts[kind] = self.counts.get(kind, 0) + 1
        kept = self.evidence.setdefault(kind, [])
        if len(kept) < _MAX_EVIDENCE_PER_SIGNAL:
            kept.append(evidence)

    def signals(self) -> list[Signal]:
        order = list(SIGNAL_TITLES)
        return [
            Signal(kind, self.evidence[kind], self.counts[kind], self.notes.get(kind, ""))
            for kind in sorted(self.counts, key=order.index)
        ]


def _own_data_names(app: str) -> frozenset[str]:
    return frozenset({app, app.replace("-", "_"), app.replace("_", "-")})


def _python_tree(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError):
        return None


def _docstring_lines(tree: ast.Module | None) -> frozenset[int]:
    """The line numbers of every module, class and function docstring: prose about a service is not a use of it."""
    if tree is None:
        return frozenset()
    skipped: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) or not node.body:
            continue
        first = node.body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            skipped.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return frozenset(skipped)


def _scan_lines(
    collector: _Collector, relative: str, lines: Sequence[str], own_data: frozenset[str], skipped: frozenset[int]
) -> None:
    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or _is_prose(stripped) or number in skipped:
            continue
        for kind, patterns in _LINE_PATTERNS.items():
            label = next((label for label, pattern in patterns if pattern.search(line)), None)
            if label is not None:
                collector.add(kind, Evidence(relative, number, _clip(line), label))
        other = next((name for name in _OTHER_APP_DATA.findall(line) if name not in own_data), None)
        if other is not None:
            collector.add(
                READS_OUTSIDE_OWN_DATA, Evidence(relative, number, _clip(line), f"another app's data ({other})")
            )


def _route_write_methods(decorator: ast.expr) -> frozenset[str]:
    """The write methods a Flask/FastAPI-style route decorator registers (``@x.post``, ``@x.route(methods=[...])``)."""
    if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
        return frozenset()
    attribute = decorator.func.attr.upper()
    if attribute in _WRITE_METHODS:
        return frozenset({attribute})
    if attribute not in ("ROUTE", "API_ROUTE", "ADD_URL_RULE"):
        return frozenset()
    for keyword in decorator.keywords:
        if keyword.arg == "methods" and isinstance(keyword.value, (ast.List, ast.Tuple, ast.Set)):
            return (
                frozenset(
                    element.value.upper()
                    for element in keyword.value.elts
                    if isinstance(element, ast.Constant) and isinstance(element.value, str)
                )
                & _WRITE_METHODS
            )
    return frozenset()


def _scan_python_routes(collector: _Collector, relative: str, tree: ast.Module | None, lines: Sequence[str]) -> None:
    if tree is None:
        return
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            methods = _route_write_methods(decorator)
            if not methods:
                continue
            start = min(item.lineno for item in node.decorator_list)
            handler = "\n".join(lines[start - 1 : (node.end_lineno or node.lineno)])
            if not _IDENTITY_IN_HANDLER.search(handler):
                label = f"{'/'.join(sorted(methods))} {node.name}"
                collector.add(
                    WRITE_ROUTES_WITHOUT_IDENTITY_CHECK,
                    Evidence(relative, decorator.lineno, _clip(lines[decorator.lineno - 1]), label),
                )
            break


def _scan_non_python_routes(collector: _Collector, relative: str, lines: Sequence[str]) -> None:
    for index, line in enumerate(lines):
        match = _NON_PYTHON_WRITE_ROUTE.search(line)
        if match is None or _is_prose(line.strip()):
            continue
        handler = "\n".join(lines[index : index + _NON_PYTHON_HANDLER_LINES])
        if not _IDENTITY_IN_HANDLER.search(handler):
            collector.add(
                WRITE_ROUTES_WITHOUT_IDENTITY_CHECK,
                Evidence(relative, index + 1, _clip(line), f"{match.group(2).upper()} route"),
            )


def _scan_conf(collector: _Collector, repo_root: Path, conf: tuple[Path, str] | None) -> None:
    """The secret env files the app's supervisord command hands the process: the owner's keys it runs with."""
    if conf is None:
        return
    path, text = conf
    relative = path.relative_to(repo_root).as_posix() if path.is_relative_to(repo_root) else str(path)
    for number, line in enumerate(text.splitlines(), start=1):
        for secret in dict.fromkeys(_SECRET_ENV_FILE.findall(line)):
            collector.add(USES_OWNER_SECRETS, Evidence(relative, number, secret, "secret file given at start"))


def scan(
    app_name: str,
    repo_root: Path = DEFAULT_REPO_ROOT,
    apps_toml_path: Path = APPS_TOML_PATH,
) -> ScanResult:
    """Scan one app: its apps.toml row, its supervisord program, and its source tree.

    ``apps_toml_path`` is relative to ``repo_root`` unless absolute. Deterministic and read-only; the signals seed a
    review, they never decide one. Each kind of signal is documented in ``SIGNAL_TITLES``; an app whose code cannot be
    found gets the ``source_not_found`` concern rather than a clean result.
    """
    location = _AppLocation(app_name, repo_root, apps_toml_path)
    row, program, conf = location.row, location.program, location.conf
    source_dir, found_by = location.source_dir, location.found_by
    flags = {flag: row[flag] for flag in ("internal", "system", "critical") if row is not None and flag in row}

    collector = _Collector()
    _scan_conf(collector, repo_root, conf)
    files_scanned = 0
    if source_dir is None:
        collector.add(
            SOURCE_NOT_FOUND,
            Evidence(location.toml_path.as_posix(), 0, f"program={program or '-'}", "no source directory"),
        )
        fingerprint = code_fingerprint(None, repo_root, conf)
    else:
        files = _list_files(repo_root, source_dir)
        own_data = _own_data_names(app_name)
        for path in files:
            if path.suffix not in _CODE_SUFFIXES or _is_test_path(path) or _is_browser_side(path, source_dir):
                continue
            try:
                if (repo_root / path).stat().st_size > _MAX_SCANNED_FILE_BYTES:
                    continue
                text = (repo_root / path).read_text(errors="replace")
            except OSError:
                continue
            files_scanned += 1
            lines = text.splitlines()
            relative = path.as_posix()
            if path.suffix == ".py":
                tree = _python_tree(text)
                _scan_lines(collector, relative, lines, own_data, _docstring_lines(tree))
                _scan_python_routes(collector, relative, tree, lines)
            else:
                _scan_lines(collector, relative, lines, own_data, frozenset())
                _scan_non_python_routes(collector, relative, lines)
        fingerprint = code_fingerprint(source_dir, repo_root, conf)
        if files_scanned == 0:
            collector.add(
                SOURCE_NOT_FOUND,
                Evidence(source_dir.as_posix(), 0, "no server-side code files here", "empty source directory"),
            )
    if WRITE_ROUTES_WITHOUT_IDENTITY_CHECK in collector.counts and (
        READS_IDENTITY in collector.counts or OWNER_CHECKS in collector.counts
    ):
        collector.notes[WRITE_ROUTES_WITHOUT_IDENTITY_CHECK] = (
            "the app does read identity elsewhere (a before_request hook or a helper may cover these); read each handler"
        )
    registered_app = next(
        (app for app in parse_registered_apps(location.apps_toml_text) if app.name == app_name), None
    )
    return ScanResult(
        app=app_name,
        is_registered=registered_app is not None,
        flags=flags,
        is_link_shareable=registered_app is not None
        and registered_app.is_grantable
        and registered_app.is_link_shareable,
        program=program,
        source_dir=source_dir.as_posix() if source_dir is not None else None,
        source_dir_found_by=found_by,
        code_fingerprint=fingerprint,
        files_scanned=files_scanned,
        signals=collector.signals(),
    )


def current_fingerprint(
    app_name: str, repo_root: Path = DEFAULT_REPO_ROOT, apps_toml_path: Path = APPS_TOML_PATH
) -> str:
    """The app's code fingerprint now, without the full scan."""
    location = _AppLocation(app_name, repo_root, apps_toml_path)
    return code_fingerprint(location.source_dir, repo_root, location.conf)


# --- the review record -------------------------------------------------------------------------------------------


def _str_field(raw: Mapping[str, object], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str):
        raise LinkSafetyError(f"{key} must be a string")
    return value


def _optional_str_field(raw: Mapping[str, object], key: str) -> str | None:
    value = raw.get(key)
    if value is not None and not isinstance(value, str):
        raise LinkSafetyError(f"{key} must be a string or null")
    return value


def _int_field(raw: Mapping[str, object], key: str) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise LinkSafetyError(f"{key} must be an integer")
    return value


def _str_list_field(raw: Mapping[str, object], key: str) -> tuple[str, ...]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise LinkSafetyError(f"{key} must be a list of strings")
    return tuple(cast(list[str], value))


def _risk(value: object, key: str) -> Risk:
    if value not in RISKS:
        raise LinkSafetyError(f"{key} must be one of {', '.join(RISKS)}")
    return cast(Risk, value)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso(value: str, key: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise LinkSafetyError(f"{key} is not an ISO time: {value!r}") from exc
    if parsed.tzinfo is None:
        raise LinkSafetyError(f"{key} must carry a timezone: {value!r}")
    return parsed


class ReviewRecord:
    """One app's safety review: what the scan saw, the reviewer's judgement, and the owner's confirmation.

    Stored as ``<reviews_dir>/<app>.json`` with mode 0600.
    """

    def __init__(
        self,
        app: str,
        reviewed_at: datetime,
        code_fingerprint: str,
        signals: Mapping[str, object],
        risk: Risk,
        personal_data: Sequence[str],
        findings: Sequence[str],
        safer_options: Sequence[str],
        reviewer: str,
        owner_confirmed_at: datetime | None = None,
        owner_confirmed_risk: Risk | None = None,
    ) -> None:
        self.app = app
        self.reviewed_at = reviewed_at
        self.code_fingerprint = code_fingerprint
        self.signals = dict(signals)
        self.risk: Risk = risk
        self.personal_data = tuple(personal_data)
        self.findings = tuple(findings)
        self.safer_options = tuple(safer_options)
        self.reviewer = reviewer
        self.owner_confirmed_at = owner_confirmed_at
        self.owner_confirmed_risk: Risk | None = owner_confirmed_risk

    @property
    def is_owner_confirmed(self) -> bool:
        """Whether the owner said yes to this review's risk (a re-review at a new risk needs a new yes)."""
        return self.owner_confirmed_at is not None and self.owner_confirmed_risk == self.risk

    def scan_kinds(self) -> frozenset[str] | None:
        """The signal kinds the review's scan saw: empty for a clean scan, None when the record carries no readable
        scan (so a monitor cannot tell what changed, and says nothing about signals rather than comparing to nothing)."""
        try:
            return ScanResult.from_json(self.signals).kinds()
        except LinkSafetyError:
            return None

    def to_json(self) -> dict[str, object]:
        return {
            "app": self.app,
            "reviewed_at": _iso(self.reviewed_at),
            "code_fingerprint": self.code_fingerprint,
            "signals": self.signals,
            "risk": self.risk,
            "personal_data": list(self.personal_data),
            "findings": list(self.findings),
            "safer_options": list(self.safer_options),
            "reviewer": self.reviewer,
            "owner_confirmed_at": None if self.owner_confirmed_at is None else _iso(self.owner_confirmed_at),
            "owner_confirmed_risk": self.owner_confirmed_risk,
        }

    @classmethod
    def from_json(cls, raw: object) -> "ReviewRecord":
        if not is_json_object(raw):
            raise LinkSafetyError("a review must be a JSON object")
        signals = raw.get("signals", {})
        if not is_json_object(signals):
            raise LinkSafetyError("signals must be an object")
        confirmed_at = _optional_str_field(raw, "owner_confirmed_at")
        confirmed_risk = raw.get("owner_confirmed_risk")
        return cls(
            app=_str_field(raw, "app"),
            reviewed_at=_parse_iso(_str_field(raw, "reviewed_at"), "reviewed_at"),
            code_fingerprint=_str_field(raw, "code_fingerprint"),
            signals=signals,
            risk=_risk(raw.get("risk"), "risk"),
            personal_data=_str_list_field(raw, "personal_data"),
            findings=_str_list_field(raw, "findings"),
            safer_options=_str_list_field(raw, "safer_options"),
            reviewer=_str_field(raw, "reviewer"),
            owner_confirmed_at=None if confirmed_at is None else _parse_iso(confirmed_at, "owner_confirmed_at"),
            owner_confirmed_risk=None if confirmed_risk is None else _risk(confirmed_risk, "owner_confirmed_risk"),
        )


_APP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def review_path(app_name: str, reviews_dir: Path = DEFAULT_REVIEWS_DIR) -> Path:
    if not _APP_NAME.match(app_name) or ".." in app_name:
        raise LinkSafetyError(f"not an app name: {app_name!r}")
    return reviews_dir / f"{app_name}.json"


def load_review(app_name: str, reviews_dir: Path = DEFAULT_REVIEWS_DIR) -> ReviewRecord | None:
    """The app's review, or None when it has none. Raises LinkSafetyError on a malformed file."""
    path = review_path(app_name, reviews_dir)
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise LinkSafetyError(f"{path} is not JSON: {exc}") from exc
    record = ReviewRecord.from_json(raw)
    if record.app != app_name:
        raise LinkSafetyError(f"{path} is a review of {record.app!r}, not {app_name!r}")
    return record


def save_review(record: ReviewRecord, reviews_dir: Path = DEFAULT_REVIEWS_DIR) -> Path:
    """Write the review atomically, mode 0600, in a 0700 directory; answers its path."""
    path = review_path(record.app, reviews_dir)
    reviews_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_text_atomic(path, json.dumps(record.to_json(), indent=2, sort_keys=False) + "\n", 0o600)
    return path


def status_of(record: ReviewRecord | None, fingerprint: str) -> ReviewStatus:
    """``missing`` with no review, ``stale`` when the code changed since it, else ``fresh``."""
    if record is None:
        return "missing"
    return "fresh" if record.code_fingerprint == fingerprint else "stale"


def record_owner_confirmation(
    app_name: str,
    risk: Risk,
    current_code_fingerprint: str,
    now: datetime,
    reviews_dir: Path = DEFAULT_REVIEWS_DIR,
) -> ReviewRecord:
    """Record the owner's explicit yes to the risk the warning showed them, and answer the updated review.

    Refuses (LinkSafetyError) when there is no review, the review is stale against ``current_code_fingerprint``, or
    ``risk`` is not the review's risk -- the owner must confirm the risk they were actually shown.
    """
    record = load_review(app_name, reviews_dir)
    if record is None:
        raise LinkSafetyError(f"{app_name} has no safety review; review it before opening its link")
    if status_of(record, current_code_fingerprint) != "fresh":
        raise LinkSafetyError(f"{app_name}'s code changed since its review; review it again first")
    if risk != record.risk:
        raise LinkSafetyError(f"{app_name} was reviewed as {record.risk} risk, not {risk}")
    record.owner_confirmed_at = now
    record.owner_confirmed_risk = risk
    save_review(record, reviews_dir)
    return record


# --- the owner's warning -----------------------------------------------------------------------------------------

RISK_MEANINGS: Final[Mapping[Risk, str]] = {
    "high": (
        "A stranger with the link could see your personal information, act as you on one of your accounts, "
        "run things on your computer, or run up costs on your accounts with no limit."
    ),
    "medium": "Visitors could see or change things other visitors put in, or cause small costs.",
    "low": "Visitors only see public information or their own private space. Nothing of yours is exposed.",
}
SANDBOX_OPTION: Final[str] = (
    "Give every visitor their own private, locked space in the app, so nobody sees anyone else's "
    "information and your own stays out of reach. I can set this up for you."
)
INVITE_OPTION: Final[str] = (
    "Share it only with people you name, by their email, instead of with anyone who has the link."
)
_RULE: Final[str] = "=" * 72


def warning_text(record: ReviewRecord, display_name: str | None = None) -> str:
    """The big plain-English warning shown to the owner before an app's link is opened.

    Written for a non-technical reader: the risk and what it means, what a stranger with the link could see, the
    other risks, the safer ways to share (the per-person space and named invites always first), and how to undo it.
    """
    name = display_name or record.app
    lines = [
        _RULE,
        f"WARNING: anyone who has the link to {name} will be able to get in.",
        _RULE,
        "",
        "They only need to sign in with a free Imbue account, which anyone can make. You will not be asked "
        "first, and you will only learn who came in afterwards.",
        "",
        f"Risk: {record.risk.upper()}. {RISK_MEANINGS[record.risk]}",
        "",
        "What a stranger with the link could see:",
    ]
    lines.extend(f"  - {item}" for item in record.personal_data or ("Nothing personal of yours was found.",))
    if record.findings:
        lines.extend(["", "Other risks:"])
        lines.extend(f"  - {item}" for item in record.findings)
    lines.extend(["", "Safer ways to share it:", f"  - {SANDBOX_OPTION}", f"  - {INVITE_OPTION}"])
    lines.extend(f"  - {item}" for item in record.safer_options if item not in (SANDBOX_OPTION, INVITE_OPTION))
    lines.extend(
        [
            "",
            "You can turn the link off at any time. New requests stop straight away, but a live connection "
            "that is already open may last until it closes.",
            f"Checked on {record.reviewed_at.astimezone(timezone.utc):%Y-%m-%d}. If {name} changes, it will be "
            "checked again before you are told it is still safe.",
            _RULE,
        ]
    )
    return "\n".join(lines)


# --- monitoring --------------------------------------------------------------------------------------------------

FindingKind = Literal["missing_review", "stale_review", "unconfirmed_review", "signals_worse", "new_visitors"]


class LinkAdmission:
    """One visitor the gateway let into an app by its link-only setting alone."""

    def __init__(self, app: str, user_id: str, email: str, at: datetime) -> None:
        self.app = app
        self.user_id = user_id
        self.email = email
        self.at = at


class Finding:
    """One thing the owner should hear about a link-open app, in plain English.

    ``key`` is stable while the situation lasts, so ``is_repeat`` marks what the last run already reported.
    """

    def __init__(self, app: str, kind: FindingKind, message: str, key: str, is_repeat: bool) -> None:
        self.app = app
        self.kind: FindingKind = kind
        self.message = message
        self.key = key
        self.is_repeat = is_repeat


class MonitorState:
    """What the last monitor run saw: the newest link admission it counted and the findings it reported."""

    def __init__(self, last_admission_at: datetime | None, reported_keys: Iterable[str]) -> None:
        self.last_admission_at = last_admission_at
        self.reported_keys = frozenset(reported_keys)

    def to_json(self) -> dict[str, object]:
        return {
            "last_admission_at": None if self.last_admission_at is None else _iso(self.last_admission_at),
            "reported_keys": sorted(self.reported_keys),
        }

    @classmethod
    def from_json(cls, raw: object) -> "MonitorState":
        if not is_json_object(raw):
            raise LinkSafetyError("monitor state must be an object")
        last = _optional_str_field(raw, "last_admission_at")
        return cls(
            last_admission_at=None if last is None else _parse_iso(last, "last_admission_at"),
            reported_keys=_str_list_field(raw, "reported_keys"),
        )


def load_monitor_state(path: Path = DEFAULT_MONITOR_STATE_PATH) -> MonitorState:
    """The last run's state; an absent file is a first run. Raises LinkSafetyError on a malformed file."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return MonitorState(None, ())
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise LinkSafetyError(f"{path} is not JSON: {exc}") from exc
    return MonitorState.from_json(raw)


def save_monitor_state(state: MonitorState, path: Path = DEFAULT_MONITOR_STATE_PATH) -> None:
    write_text_atomic(path, json.dumps(state.to_json(), indent=2) + "\n", 0o600)


_CLOSE_HINT: Final[str] = "To close it now, ask in chat to turn off link sharing for {app}."


def _app_findings(
    app: str, review: ReviewRecord | None, scan_result: ScanResult | None
) -> list[tuple[FindingKind, str, str]]:
    """``(kind, key, message)`` for one link-open app's review and code (without a scan, only a missing review)."""
    close = _CLOSE_HINT.format(app=app)
    if review is None:
        return [
            (
                "missing_review",
                f"{app}:missing",
                f"{app} is open to anyone with its link, but it was never checked for safety. "
                f"Ask for a link-sharing safety review of {app}. {close}",
            )
        ]
    if scan_result is None:
        return []
    found: list[tuple[FindingKind, str, str]] = []
    if review.code_fingerprint != scan_result.code_fingerprint:
        found.append(
            (
                "stale_review",
                f"{app}:stale:{scan_result.code_fingerprint}",
                f"{app} is open to anyone with its link, and its code changed since its safety review on "
                f"{review.reviewed_at.astimezone(timezone.utc):%Y-%m-%d}. Ask for a fresh review of {app}. {close}",
            )
        )
    elif not review.is_owner_confirmed:
        found.append(
            (
                "unconfirmed_review",
                f"{app}:unconfirmed:{review.code_fingerprint}",
                f"{app} is open to anyone with its link, but you never confirmed its {review.risk}-risk safety "
                f"review. Ask to see the warning for {app} and confirm or close it. {close}",
            )
        )
    baseline = review.scan_kinds()
    # A clean earlier scan (an empty set) is a baseline like any other: a concern that appears since is news.
    if baseline is not None:
        now_kinds = scan_result.kinds()
        new_concerns = sorted((now_kinds - baseline) & CONCERN_KINDS)
        lost_mitigations = sorted((baseline - now_kinds) & MITIGATION_KINDS)
        changes = [SIGNAL_TITLES[kind].lower() for kind in new_concerns] + [
            f"no longer: {SIGNAL_TITLES[kind].lower()}" for kind in lost_mitigations
        ]
        if changes:
            found.append(
                (
                    "signals_worse",
                    f"{app}:worse:{','.join(new_concerns)}|{','.join(lost_mitigations)}",
                    f"{app} looks riskier than when it was reviewed: {'; '.join(changes)}. "
                    f"Ask for a fresh safety review of {app}. {close}",
                )
            )
    return found


def monitor_findings(
    link_open_apps: Sequence[str],
    reviews: Mapping[str, ReviewRecord | None],
    scans: Mapping[str, ScanResult],
    admissions: Sequence[LinkAdmission],
    last_seen: MonitorState,
) -> tuple[list[Finding], MonitorState]:
    """Everything the owner should hear about the apps open by link, and the state for the next run.

    Pure: the caller gathers ``link_open_apps`` (link-open and shareable), their ``reviews`` and current ``scans``,
    and the ``admissions`` read from the gateway's log. An app without a scan is checked as missing its review only.
    Visitors are counted once: those admitted after ``last_seen.last_admission_at``. Never closes anything.
    """
    raw: list[tuple[str, FindingKind, str, str]] = []
    for app in sorted(set(link_open_apps)):
        raw.extend(
            (app, kind, key, message) for kind, key, message in _app_findings(app, reviews.get(app), scans.get(app))
        )

    new_admissions = [
        admission
        for admission in admissions
        if last_seen.last_admission_at is None or admission.at > last_seen.last_admission_at
    ]
    by_app: dict[str, list[LinkAdmission]] = {}
    for admission in sorted(new_admissions, key=lambda item: item.at):
        by_app.setdefault(admission.app, []).append(admission)
    for app, visits in sorted(by_app.items()):
        people = list(dict.fromkeys(visit.email or visit.user_id for visit in visits))
        still_open = "" if app in link_open_apps else " Its link is closed now."
        raw.append(
            (
                app,
                "new_visitors",
                f"{app}:visitors:{_iso(visits[-1].at)}",
                f"{len(people)} new {'person' if len(people) == 1 else 'people'} came into {app} through its link: "
                f"{', '.join(people)}.{still_open}",
            )
        )

    findings = [Finding(app, kind, message, key, key in last_seen.reported_keys) for app, kind, key, message in raw]
    newest = max((admission.at for admission in admissions), default=None)
    if last_seen.last_admission_at is not None and (newest is None or newest < last_seen.last_admission_at):
        newest = last_seen.last_admission_at
    state = MonitorState(newest, (finding.key for finding in findings if finding.kind != "new_visitors"))
    return findings, state
