"""Small server that holds a registered service in a labeled "preview" frame.

A pre-merge preview is just another registered service served raw at its own
browser origin, so by default it renders as a bare window -- visually
indistinguishable from the live interface. This server wraps that inner
service in a page that holds it on a stage inside a pale frame, so the window
reads as a preview: of a *proposed change* (``--kind change``), or of an early
*UI sketch* of an app that is not built yet (``--kind mock``). The window's
title says which (``preview_frame.frame_window_title``); the frame itself
carries no text.

A frame given ``--chat-id`` (the chat that put it up) carries the user's two
answers as buttons in a bar under the stage. The confirming one ("Looks good"
for a sketch, "Looks good, apply it" for a change) POSTs to this
server, which sends that message to the chat as whoever clicked it (passing on
the ``X-Imbue-Identity`` header the request came with); "Request changes" asks
the shell to bring that chat forward. A sketch's page reports its controls that
are not built: the one the pointer or keyboard focus is on, which this page
labels "Not built yet" in a tooltip above it, and one that was used, which it
answers with a callout by the click. How a send went is a toast over the stage.

A frame's phase record (``preview_frame.PhaseRecord``) puts something else in
the window, which stays up throughout. While the agent rebuilds what the frame
shows in answer to the user's feedback, or finalizes the app the user accepted
a sketch of, the page puts the workspace's avatar, working, in the framed
page's place and a line ("Rebuilding based on your feedback", "Finalizing your
app") in the answers' place. Once the real app is ready behind a sketch and
waits for the user's word, the page keeps the sketch and puts "Ready when you
are" and a "Use the real app" button in the answers' place; the button sends
that message to the chat as the confirming answer is sent. The page learns its
phase by asking this server every second (``FRAME_STATE_PATH``), which reads
the record and asks the chat app whether the chat doing the work, and the
worker a finalizing record names, are still busy; work whose agents all went
idle first shows as stopped. Once the record is gone, the page loads the
framed page again in place and its answers come back.

The page wears the workspace's design system as any plain-HTML app page does:
it loads the page kit the shell builds, and this server serves the kit, the
workspace's themes, the workspace colour's keys and the design fonts from its
own origin.

It is deliberately service-agnostic. Given any inner service name already
registered via ``forward_port.py``, plus what it shows, it serves the frame
page -- so the same mechanism can wrap a preview of any service, not just the
system interface itself.

The wrapper itself is registered as its own service, so it is served at its
own origin too. Every service origin prefixes the service's registered origin
label (``<name>-<rand>``, minted by ``forward_port``) as one hostname label on
the workspace host, and the workspace host cannot be known server-side -- so
the wrapper looks the inner service's label up in the app registry on each
request, and the page's JavaScript derives the inner iframe's ``src`` from
``location.host`` by swapping the wrapper's own leading label for that label.
A share routes only registered labels, never a bare service name.

It runs from the root venv, from the repo root (where the page kit and the
themes are read from); ``serve_isolated_instance`` launches it by its path under
its own interpreter. The Flask server itself is ``preview_wrapper_app``. To run
it by hand:

    uv run --no-sync .agents/shared/scripts/agents_shared/preview_wrapper_server.py --port 8200 \\
        --apps-file data/.state/apps.toml --inner-service chat-preview-app --title "Chat"
"""

import argparse
import html
import json
import re
import sys
import time
import tomllib
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Final, NamedTuple

from chat_background_tasks.listing import (
    AGENTS_PATH,
    ChatAppUnavailableError,
    chats_from_agents_payload,
    get_json,
)
from workspace_bare_scripts import message_chat
from workspace_layout.errors import ShellUnreachableError
from workspace_layout.shell_url import shell_base_url
from workspace_layout.transport import HTTP_SUCCESS_RANGE, exchange_with_shell

from agents_shared.preview_frame import (
    FRAME_COPY_BY_KIND,
    NOT_BUILT_HOVER_MESSAGE_TYPE,
    NOT_BUILT_MESSAGE_TYPE,
    SWITCH_LABEL,
    SWITCHED_STATUS,
    FrameKind,
    FramePhase,
    PhaseRecord,
    RecordedPhase,
    frame_window_title,
    read_phase_record,
)

CONFIRM_PATH: Final[str] = "/api/confirm"
SWITCH_PATH: Final[str] = "/api/switch"
FRAME_STATE_PATH: Final[str] = "/api/frame-state"
# Where the page draws an avatar design other than the character, by its design id and mood.
AVATAR_PATH_PREFIX: Final[str] = "/_avatar/"
# The design the shell draws as a live rig rather than serving as an image: the page draws it with the
# ``<imbue-character>`` element (``workspace_character.js``), and it is the design when the shell cannot say.
IMBUE_CHARACTER_DESIGN_ID: Final[str] = "imbue-character"
# How long the frame waits on the shell for the avatar: the page asks again a second later.
_SHELL_TIMEOUT_SECONDS: Final[float] = 3.0
# A catalog id as the shell mints them (``DesignId``): what may be put into the shell's URL.
_DESIGN_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"[a-z][a-z0-9-]{0,47}")


class ChatSendResult(NamedTuple):
    """How a send to the chat ended: whether the chat took it, and the chat app's reason when it did not."""

    is_delivered: bool
    detail: str


# Sends ``text`` to the chat ``chat_id`` as the sender the identity header names (None: the owner).
ChatSender = Callable[[str, str, str | None], ChatSendResult]


def chat_sender_through_chat_app(apps_file: Path) -> ChatSender:
    """The sender that posts to the chat app registered in ``apps_file``, as ``message_chat`` does."""

    def send(chat_id: str, text: str, identity_header: str | None) -> ChatSendResult:
        base_url = message_chat.chat_app_url(
            {message_chat.ENV_APPS_FILE: str(apps_file)}, Path.cwd()
        )
        result = message_chat.send_through_chat_app(
            base_url,
            chat_id,
            text,
            uuid.uuid4().hex,
            time.monotonic,
            time.sleep,
            identity_header,
        )
        if result.outcome is message_chat.Outcome.BLOCKED:
            sys.stderr.write(
                f"confirm: chat {chat_id} took the message behind a dialog: {result.detail}\n"
            )
        is_delivered = result.outcome in (
            message_chat.Outcome.DELIVERED,
            message_chat.Outcome.BLOCKED,
        )
        return ChatSendResult(is_delivered=is_delivered, detail=result.detail)

    return send


# Whether the chat ``chat_id`` is busy (a turn in flight, or a background task it waits on); None when the chat app
# cannot say.
ChatBusyReader = Callable[[str], bool | None]


def chat_busy_reader_through_chat_app(apps_file: Path) -> ChatBusyReader:
    """The reader that asks the chat app registered in ``apps_file``, as ``background_tasks.py is-busy`` does.

    It never falls back to the background task files, as that script does: they cannot see a turn in flight, so a
    chat in the middle of a rebuild would read as idle and the rebuild as stopped.
    """

    def is_busy(chat_id: str) -> bool | None:
        base_url = message_chat.chat_app_url(
            {message_chat.ENV_APPS_FILE: str(apps_file)}, Path.cwd()
        )
        try:
            chats = chats_from_agents_payload(get_json(base_url, AGENTS_PATH))
        except ChatAppUnavailableError as exc:
            sys.stderr.write(
                f"frame state: could not ask about chat {chat_id}: {exc}\n"
            )
            return None
        return any(chat.chat_id == chat_id and chat.is_busy for chat in chats)

    return is_busy


class ShellAvatars:
    """The workspace's avatar, as the shell at ``shell_url`` serves it: which design is chosen, and its images."""

    def __init__(self, shell_url: str | None = None) -> None:
        self.shell_url = shell_url if shell_url is not None else shell_base_url()

    def selected_design(self) -> str:
        """The design the workspace shows: the selected one, else the listing's default once the selected one is gone
        from the catalog; the character, as the shell draws it, when the shell cannot say."""
        try:
            status, answer = exchange_with_shell(
                "GET", f"{self.shell_url}/api/avatars", None, _SHELL_TIMEOUT_SECONDS
            )
        except ShellUnreachableError as exc:
            sys.stderr.write(f"frame state: could not read the avatar: {exc}\n")
            return IMBUE_CHARACTER_DESIGN_ID
        if status not in HTTP_SUCCESS_RANGE or not isinstance(answer, dict):
            sys.stderr.write(
                f"frame state: the shell answered HTTP {status} without a listing of the avatars\n"
            )
            return IMBUE_CHARACTER_DESIGN_ID
        designs = answer.get("designs")
        listed_ids = {
            design.get("id")
            for design in (designs if isinstance(designs, list) else [])
            if isinstance(design, dict)
        }
        for candidate in (answer.get("selected"), answer.get("default")):
            if is_design_id(candidate) and candidate in listed_ids:
                return str(candidate)
        return IMBUE_CHARACTER_DESIGN_ID

    def design_image(self, design_id: str, mood: str) -> str | None:
        """The design's SVG image wearing ``mood``, or None when the shell does not serve it."""
        try:
            status, answer = exchange_with_shell(
                "GET",
                f"{self.shell_url}/api/avatars/{design_id}/image.svg?mood={mood}",
                None,
                _SHELL_TIMEOUT_SECONDS,
            )
        except ShellUnreachableError as exc:
            sys.stderr.write(f"frame: could not read avatar {design_id}: {exc}\n")
            return None
        if status not in HTTP_SUCCESS_RANGE or not isinstance(answer, str):
            sys.stderr.write(
                f"frame: the shell answered HTTP {status} without an image of avatar {design_id}\n"
            )
            return None
        return answer


def is_design_id(value: object) -> bool:
    return isinstance(value, str) and _DESIGN_ID_PATTERN.fullmatch(value) is not None


class FrameState(NamedTuple):
    """What the frame shows now, besides where its framed page is."""

    phase: FramePhase
    # The chat whose work is in progress or stopped: the one the stopped state's button brings forward.
    working_chat_id: str | None
    # The avatar design drawn in the framed page's place while an agent works; None while the page shows.
    avatar_design: str | None

    def to_json(self) -> dict[str, str | None]:
        """The state as the page reads it, both the one it starts as and each one it polls."""
        return {
            "phase": self.phase.value,
            "working_chat_id": self.working_chat_id,
            "avatar_design": self.avatar_design,
        }


# What the page says in its answers' place in each phase that has no answers.
STATUS_LINE_BY_PHASE: Final[dict[FramePhase, str]] = {
    FramePhase.REBUILDING: "Rebuilding based on your feedback",
    FramePhase.REBUILD_STOPPED: "The rebuild stopped before it finished.",
    FramePhase.FINALIZING: "Finalizing your app",
    FramePhase.FINALIZING_STOPPED: "Finalizing stopped before your app was ready.",
    FramePhase.REAL_APP_READY: "Ready when you are",
}
_STOPPED_PHASES: Final[tuple[FramePhase, ...]] = (
    FramePhase.REBUILD_STOPPED,
    FramePhase.FINALIZING_STOPPED,
)


def read_frame_state(
    phase_record: Path | None,
    is_chat_busy: ChatBusyReader,
    avatars: ShellAvatars,
) -> FrameState:
    """The frame's phase from its record at ``phase_record`` and the busy state of the agents doing the work.

    An agent the chat app cannot answer for reads as still working: work is shown as stopped only on the chat
    app's word.
    """
    record = read_phase_record(phase_record) if phase_record is not None else None
    if record is None:
        return FrameState(FramePhase.READY, working_chat_id=None, avatar_design=None)
    if record.phase is RecordedPhase.REAL_APP_READY:
        return FrameState(
            FramePhase.REAL_APP_READY, working_chat_id=None, avatar_design=None
        )
    return FrameState(
        _working_phase(record, is_chat_busy),
        working_chat_id=record.chat_id,
        avatar_design=avatars.selected_design(),
    )


def _working_phase(record: PhaseRecord, is_chat_busy: ChatBusyReader) -> FramePhase:
    """Whether the rebuild or the finalizing ``record`` names is going or stopped. A worker is its own chat, so it
    is asked about by its agent id."""
    is_finalizing = record.phase is RecordedPhase.FINALIZING
    watched = [
        agent
        for agent in (
            record.chat_id,
            record.worker_agent_id if is_finalizing else None,
        )
        if agent is not None
    ]
    is_going = not watched or any(is_chat_busy(agent) is not False for agent in watched)
    if is_finalizing:
        return FramePhase.FINALIZING if is_going else FramePhase.FINALIZING_STOPPED
    return FramePhase.REBUILDING if is_going else FramePhase.REBUILD_STOPPED


# A single hostname label; the registry is a file other programs write, and the
# label is written into the page's script. Underscores are admitted because a
# label minted before ``forward_port`` turned them into hyphens keeps its own.
_ORIGIN_LABEL_PATTERN = re.compile(
    r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?", re.IGNORECASE
)


def registered_origin_label(apps_file: Path, service_name: str) -> str | None:
    """The origin label ``service_name`` is registered under in ``apps_file``; None when it has no valid one.

    Read on every request rather than once at startup: a service removed and
    registered again while its frame is up is given a fresh label.
    """
    with apps_file.open("rb") as registry_file:
        registry = tomllib.load(registry_file)
    for app in registry.get("apps", []):
        if isinstance(app, dict) and app.get("name") == service_name:
            label = app.get("label")
            if isinstance(label, str) and _ORIGIN_LABEL_PATTERN.fullmatch(label):
                return label
            return None
    return None


def _script_literal(value: str | None) -> str:
    """``value`` as a JS literal safe inside an inline script: with no raw ``<``, it can neither close the element
    nor open a ``<!--`` that would keep the page's own ``</script>`` from closing it."""
    return json.dumps(value).replace("<", "\\u003c")


def build_wrapper_html(
    inner_label: str,
    title: str,
    inner_path: str = "/",
    kind: FrameKind = FrameKind.CHANGE,
    chat_id: str | None = None,
    state: FrameState = FrameState(
        FramePhase.READY, working_chat_id=None, avatar_design=None
    ),
) -> str:
    """Build the frame page embedding the service at origin label ``inner_label`` in an iframe.

    ``title`` is what the frame shows; the page's title is the frame's window title
    for it (HTML-escaped). A frame with a ``chat_id`` carries ``kind``'s confirming
    answer and "Request changes" in a bar under the stage; both act on that chat.
    The inner iframe ``src`` is assigned from JavaScript because the inner service's
    origin is a sibling of the wrapper's own and can only be derived from
    ``location.host`` at render time (see the module docstring); ``inner_path`` is
    the path opened on it, so a preview can land on the page the user is looking at
    (a chat's conversation) rather than the app's root. ``state`` is what the page
    starts as, so a window opened during a rebuild never shows the page half-way
    through it, and one opened in any other phase shows that phase; the page
    follows ``FRAME_STATE_PATH`` from then on.
    """
    if not inner_path.startswith("/"):
        raise ValueError(f"inner path must start with '/', got {inner_path!r}")
    copy = FRAME_COPY_BY_KIND[kind]
    safe_window_title = html.escape(frame_window_title(kind, title))
    has_answers = chat_id is not None
    answers_html = (
        '\n    <div class="answers" id="answers">'
        f'<button type="button" data-variant="primary" id="confirm">{html.escape(copy.confirm_label)}</button>'
        '<button type="button" data-variant="ghost" id="request-changes">Request changes</button>'
        "</div>"
        if has_answers
        else ""
    )
    label_literal = _script_literal(inner_label)
    path_literal = _script_literal(inner_path)
    chat_literal = _script_literal(chat_id)
    confirmed_literal = _script_literal(copy.confirmed_status)
    initial_state_literal = _script_literal(json.dumps(state.to_json()))
    sketch_literal = json.dumps(kind is FrameKind.MOCK)
    switched_literal = _script_literal(SWITCHED_STATUS)
    confirm_path_literal = json.dumps(CONFIRM_PATH)
    switch_path_literal = json.dumps(SWITCH_PATH)
    frame_state_path_literal = json.dumps(FRAME_STATE_PATH)
    avatar_path_literal = json.dumps(AVATAR_PATH_PREFIX)
    character_literal = json.dumps(IMBUE_CHARACTER_DESIGN_ID)
    ready_phase_literal = json.dumps(FramePhase.READY.value)
    switch_phase_literal = json.dumps(FramePhase.REAL_APP_READY.value)
    stopped_phases_literal = json.dumps([phase.value for phase in _STOPPED_PHASES])
    status_lines_literal = _script_literal(
        json.dumps({phase.value: line for phase, line in STATUS_LINE_BY_PHASE.items()})
    )
    not_built_literal = json.dumps(NOT_BUILT_MESSAGE_TYPE)
    not_built_hover_literal = json.dumps(NOT_BUILT_HOVER_MESSAGE_TYPE)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content">
<title>{safe_window_title}</title>
<link rel="stylesheet" href="/_static/workspace_theme.css">
<style>
  /* In a layer, so a theme's unlayered rules reach the frame wherever they set something. */
  @layer frame {{
    html {{ height: 100%; }}
    /* The pale frame holds the previewed app on all four sides, so the whole window reads as a preview. */
    body {{
      box-sizing: border-box;
      display: flex; flex-direction: column;
      height: 100%; height: 100svh;
      padding: calc(12px + env(safe-area-inset-top)) calc(12px + env(safe-area-inset-right))
        calc(12px + env(safe-area-inset-bottom)) calc(12px + env(safe-area-inset-left));
      background: var(--color-surface-warning);
      color: var(--color-content-on-warning);
    }}
    .stage {{
      position: relative;
      flex: 1 1 auto; min-height: 0;
      border-radius: var(--radius-lg); overflow: hidden;
      background: var(--color-surface);
    }}
    .stage-frame {{ display: block; width: 100%; height: 100%; border: 0; }}
    /* While an agent works on what comes next, the avatar takes the framed page's place, over the whole stage, on
       the frame's own colour. */
    .stage:has(> .working:not([hidden])) {{ background: var(--color-surface-warning); }}
    .working {{
      position: absolute; inset: 0;
      display: flex; align-items: center; justify-content: center;
    }}
    .working[hidden] {{ display: none; }}
    .working-avatar {{ width: 96px; height: 96px; }}
    .working-avatar img {{ display: block; width: 100%; height: 100%; }}
    .toast {{
      position: absolute; left: 50%; bottom: 12px; translate: -50% 0;
      box-sizing: border-box; width: max-content; max-width: calc(100% - 24px);
    }}
    .toast[hidden] {{ display: none; }}
    /* What the frame says over a control of the sketch that is not built, placed from the box or
       click point the sketch's page reports. Neither takes the pointer, so the sketch keeps it. */
    .not-built-tip, .not-built-callout {{ position: fixed; pointer-events: none; z-index: var(--layer-tooltip); }}
    .not-built-tip {{ white-space: nowrap; translate: -50% -100%; }}
    .not-built-callout {{
      box-sizing: border-box; max-width: 280px;
      box-shadow: var(--shadow-overlay);
      transform-origin: top left;
      animation: not-built-callout-in var(--duration-slow) var(--ease-out) both;
    }}
    .not-built-tip[hidden], .not-built-callout[hidden] {{ display: none; }}
    @keyframes not-built-callout-in {{
      from {{ opacity: 0; transform: translateY(-4px) scale(0.96); }}
    }}
    @media (prefers-reduced-motion: reduce) {{
      .not-built-callout {{ animation: none; }}
    }}
    .answers, .phase-status {{ flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding-top: 12px; }}
    /* The kit gives a button a display of its own, which would outrank the hidden attribute. */
    .answers[hidden], .phase-status[hidden], .phase-status button[hidden] {{ display: none; }}
    /* As tall as the answers it stands in for, so the stage does not move. */
    .phase-status {{ min-height: var(--control-md); }}
    /* A phone's width: the answers grow to touch size and share the row, or take a row each. */
    @media (max-width: 479px) {{
      .answers button, .phase-status button {{ flex: 1 1 auto; height: var(--control-touch); }}
      .phase-status {{ min-height: var(--control-touch); }}
    }}
  }}
</style>
<script src="/_static/workspace_theme.js"></script>
<script src="/_static/workspace_character.js" defer></script>
</head>
<body>
  <div class="stage">
    <iframe class="stage-frame" id="preview-frame" title="{safe_window_title}"></iframe>
    <div class="working" id="working-panel" hidden><div class="working-avatar" id="working-avatar" aria-hidden="true"></div></div>
    <div class="toast" id="frame-toast" role="status" aria-live="polite" hidden></div>
  </div>{answers_html}
  <div class="phase-status" id="phase-status" role="status" aria-live="polite" hidden><span class="type-body" id="phase-text"></span><button type="button" data-variant="ghost" id="open-chat" hidden>Open the chat</button><button type="button" data-variant="primary" id="switch" hidden>{html.escape(SWITCH_LABEL)}</button></div>
  <div class="not-built-tip" data-part="tooltip" id="not-built-tip" role="tooltip" hidden>Not built yet</div>
  <div class="not-built-callout banner" data-tone="warning" id="not-built-callout" role="status" hidden>Not built yet: this sketch only shows how the app will look.</div>
  <script>
    // Derive the inner service's sibling origin from this page's own host.
    // Every service origin is <label>.<workspace-host> (the same prefix rule
    // locally and on shares), so the wrapper at <wrapper-label>.<workspace-host>
    // reaches the inner service by swapping its own leading label.
    // The origin scheme is owned by deriveAppOrigin in
    // system/libs/workspace_ui/src/origin.ts; if it changes, this sibling-swap
    // must change too.
    var previewLabel = {label_literal};
    var previewPath = {path_literal};
    var host = location.host;
    var previewFrame = document.getElementById("preview-frame");
    function innerOriginOf(label) {{
      return location.protocol + "//" + label + host.slice(host.indexOf("."));
    }}
    var innerOrigin = innerOriginOf(previewLabel);
    // The shell tells this page, not the one it frames, which theme to wear (shell:theme). Hand the last one on to
    // the framed page whenever it arrives and whenever that page loads, so the preview follows the workspace's theme.
    var lastTheme = null;
    function handOnTheme() {{
      if (lastTheme !== null && previewFrame.contentWindow) {{
        previewFrame.contentWindow.postMessage(lastTheme, innerOrigin);
      }}
    }}

    // The answers go to the chat that put the frame up. Someone viewing another person's
    // desktop (the shell's handshake says so) cannot answer for them.
    var isSketch = {sketch_literal};
    var chatId = {chat_literal};
    var confirmedStatus = {confirmed_literal};
    var switchedStatus = {switched_literal};
    var toast = document.getElementById("frame-toast");
    var answers = document.getElementById("answers");
    var requestButton = document.getElementById("request-changes");
    var confirmButton = document.getElementById("confirm");
    var openChatButton = document.getElementById("open-chat");
    var switchButton = document.getElementById("switch");
    var isViewing = false;
    var isSent = false;
    var isSwitchSent = false;
    var toastTimer = null;
    // A passing message gives way to the last lasting one (a send in flight, or one that failed), not to nothing.
    var lastingText = null;
    function say(text, isLasting) {{
      clearTimeout(toastTimer);
      toast.textContent = text;
      toast.hidden = false;
      if (isLasting) {{
        lastingText = text;
        return;
      }}
      toastTimer = setTimeout(function () {{
        if (lastingText === null) {{
          toast.hidden = true;
        }} else {{
          toast.textContent = lastingText;
        }}
      }}, 4000);
    }}
    function clearToast() {{
      clearTimeout(toastTimer);
      lastingText = null;
      toast.hidden = true;
    }}
    function settleButtons() {{
      var viewingTitle = isViewing ? "Only the person whose desktop this is can answer this preview" : "";
      openChatButton.disabled = isViewing;
      openChatButton.title = viewingTitle;
      switchButton.disabled = isViewing || isSwitchSent;
      switchButton.title = viewingTitle;
      if (confirmButton === null || requestButton === null) return;
      confirmButton.disabled = isViewing || isSent;
      requestButton.disabled = isViewing || isSent;
      confirmButton.title = viewingTitle;
      requestButton.title = viewingTitle;
    }}
    function focusChat(targetChatId) {{
      window.parent.postMessage({{ type: "shell:message", message: {{ type: "minds:focus-chat", chatId: targetChatId }} }}, "*");
    }}
    if (requestButton !== null) {{
      requestButton.addEventListener("click", function () {{
        focusChat(chatId);
        lastingText = null;
        say("Tell the chat what you'd like changed.", false);
      }});
    }}
    // Send one of the frame's answers to the chat; ``markSent`` disables its button until the send fails.
    function sendAnswer(path, sentStatus, markSent) {{
      markSent(true);
      say("Sending...", true);
      fetch(path, {{ method: "POST" }})
        .then(function (response) {{
          if (response.ok) {{
            lastingText = null;
            say(sentStatus, false);
            return;
          }}
          return response.json().catch(function () {{ return {{}}; }}).then(function (body) {{
            throw new Error(body.detail || ("the chat answered " + response.status));
          }});
        }})
        .catch(function (error) {{
          markSent(false);
          say("Could not reach the chat (" + error.message + "). Say it in the chat instead.", true);
        }});
    }}
    if (confirmButton !== null) {{
      confirmButton.addEventListener("click", function () {{
        sendAnswer({confirm_path_literal}, confirmedStatus, function (sent) {{
          isSent = sent;
          settleButtons();
        }});
      }});
    }}
    switchButton.addEventListener("click", function () {{
      sendAnswer({switch_path_literal}, switchedStatus, function (sent) {{
        isSwitchSent = sent;
        settleButtons();
      }});
    }});

    // The frame's phase. While an agent works on what comes next (a rebuild, finalizing the app), the avatar,
    // working, stands in the framed page's place and the phase's line in the answers' place; once that agent
    // went idle first, the avatar rests and a button leads back to its chat. Once the real app is ready behind
    // a sketch, the sketch stays and the one answer that swaps it in stands in the answers' place. When the page
    // shows again after work, it loads again in place and is shown once it has loaded.
    var workingPanel = document.getElementById("working-panel");
    var workingAvatar = document.getElementById("working-avatar");
    var phaseStatus = document.getElementById("phase-status");
    var phaseText = document.getElementById("phase-text");
    var characterDesign = {character_literal};
    var readyPhase = {ready_phase_literal};
    var switchPhase = {switch_phase_literal};
    var stoppedPhases = {stopped_phases_literal};
    var statusLines = JSON.parse({status_lines_literal});
    var shownPhase = null;
    var shownTarget = null;
    var workingChatId = null;
    var isRevealPending = false;
    var drawnAvatar = null;
    function showsPage(phase) {{
      return phase === readyPhase || phase === switchPhase;
    }}
    function drawAvatar(design, mood) {{
      var key = design + " " + mood;
      if (key === drawnAvatar) return;
      drawnAvatar = key;
      var drawn = workingAvatar.firstElementChild;
      if (design === characterDesign) {{
        if (drawn === null || drawn.localName !== "imbue-character") {{
          drawn = document.createElement("imbue-character");
          drawn.setAttribute("size", "96");
          workingAvatar.replaceChildren(drawn);
        }}
        drawn.setAttribute("mood", mood);
        return;
      }}
      var image = document.createElement("img");
      image.alt = "";
      image.src = {avatar_path_literal} + encodeURIComponent(design) + ".svg?mood=" + mood;
      workingAvatar.replaceChildren(image);
    }}
    // What stands under the stage in ``phase``: the answers, or the phase's line with the button it offers.
    function showBar(phase) {{
      var line = statusLines[phase];
      phaseText.textContent = line || "";
      openChatButton.hidden = stoppedPhases.indexOf(phase) === -1 || workingChatId === null;
      switchButton.hidden = phase !== switchPhase || chatId === null;
      phaseStatus.hidden = line === undefined;
      if (answers !== null) answers.hidden = line !== undefined;
    }}
    function showWorking(state) {{
      if (shownPhase === null || showsPage(shownPhase)) {{
        clearToast();
        hideTip();
        callout.hidden = true;
        previewFrame.src = "about:blank";
      }}
      isRevealPending = false;
      shownTarget = null;
      workingChatId = state.working_chat_id;
      var isStopped = stoppedPhases.indexOf(state.phase) !== -1;
      drawAvatar(state.avatar_design || characterDesign, isStopped ? "idle" : "working");
      workingPanel.hidden = false;
      showBar(state.phase);
    }}
    function showPage(phase, label, path) {{
      var target = innerOriginOf(label) + path;
      if (target !== shownTarget) {{
        isRevealPending = shownPhase !== null && !showsPage(shownPhase);
        shownTarget = target;
        innerOrigin = innerOriginOf(label);
        previewFrame.setAttribute("src", target);
      }}
      // After work, the bar changes with the stage, once the page has loaded.
      if (!isRevealPending) showBar(phase);
    }}
    function reveal() {{
      isRevealPending = false;
      // Removing the character stops its frame loop, which runs as long as it is in the page.
      workingAvatar.replaceChildren();
      drawnAvatar = null;
      workingPanel.hidden = true;
      showBar(shownPhase);
    }}
    function show(state, label, path) {{
      if (state.phase !== shownPhase) {{
        // An answer sent in one phase is not one given in the next.
        isSent = false;
        isSwitchSent = false;
        settleButtons();
      }}
      if (showsPage(state.phase)) {{
        showPage(state.phase, label, path);
      }} else {{
        showWorking(state);
      }}
      shownPhase = state.phase;
    }}
    openChatButton.addEventListener("click", function () {{
      if (workingChatId !== null) focusChat(workingChatId);
    }});
    function poll() {{
      fetch({frame_state_path_literal}, {{ cache: "no-store" }})
        .then(function (response) {{ return response.ok ? response.json() : null; }})
        .then(function (state) {{
          if (state !== null) show(state, state.inner_label, state.inner_path);
        }})
        // A wrapper booted again (a changed page, a restart) misses a beat; the next one answers.
        .catch(function () {{}})
        .then(function () {{ setTimeout(poll, 1000); }});
    }}

    // A control of the sketch that is not built: labelled once the pointer or keyboard focus has
    // rested on it for 250 ms (the page reports both the same way), and answered by a callout by the
    // click. Both are placed in this page from the sketch's own viewport, kept inside the window.
    var tip = document.getElementById("not-built-tip");
    var callout = document.getElementById("not-built-callout");
    var tipTimer = null;
    var calloutTimer = null;
    var EDGE = 8;
    function stageOffset() {{
      var box = previewFrame.getBoundingClientRect();
      return {{ left: box.left + previewFrame.clientLeft, top: box.top + previewFrame.clientTop }};
    }}
    function isFiniteNumber(value) {{ return typeof value === "number" && isFinite(value); }}
    function hideTip() {{
      clearTimeout(tipTimer);
      tip.hidden = true;
    }}
    function labelNotBuilt(box) {{
      hideTip();
      if (!box || !isFiniteNumber(box.left) || !isFiniteNumber(box.top) || !isFiniteNumber(box.width)) return;
      tipTimer = setTimeout(function () {{
        if (!callout.hidden) return;
        var offset = stageOffset();
        tip.hidden = false;
        var half = tip.offsetWidth / 2;
        var centre = offset.left + box.left + box.width / 2;
        tip.style.left = Math.min(Math.max(centre, EDGE + half), innerWidth - EDGE - half) + "px";
        tip.style.top = Math.max(offset.top + box.top - 6, EDGE + tip.offsetHeight) + "px";
      }}, 250);
    }}
    function sayNotBuiltAt(x, y) {{
      if (!isFiniteNumber(x) || !isFiniteNumber(y)) return;
      hideTip();
      clearTimeout(calloutTimer);
      var offset = stageOffset();
      // Shown afresh, so its entrance plays again on every click.
      callout.hidden = true;
      void callout.offsetWidth;
      callout.hidden = false;
      var left = Math.min(offset.left + x + 12, innerWidth - EDGE - callout.offsetWidth);
      var top = Math.min(offset.top + y + 12, innerHeight - EDGE - callout.offsetHeight);
      callout.style.left = Math.max(left, EDGE) + "px";
      callout.style.top = Math.max(top, EDGE) + "px";
      calloutTimer = setTimeout(function () {{ callout.hidden = true; }}, 2500);
    }}
    // A pointer that leaves the stage in one move can skip the sketch page's leave events, so the page
    // never says it left the control. This page sees the pointer only while it is outside the stage,
    // where it is on no control of the sketch.
    document.addEventListener("pointermove", function (event) {{
      if (event.target !== previewFrame) hideTip();
    }});

    window.addEventListener("message", function (event) {{
      var data = event.data;
      if (!data || typeof data.type !== "string") return;
      if (event.source === window.parent) {{
        if (data.type === "shell:theme") {{
          lastTheme = data;
          handOnTheme();
        }} else if (data.type === "shell:handshake") {{
          isViewing = data.isViewing === true;
          settleButtons();
        }}
        return;
      }}
      if (!isSketch || isSent || isSwitchSent || !showsPage(shownPhase) || event.source !== previewFrame.contentWindow || event.origin !== innerOrigin) return;
      if (data.type === {not_built_hover_literal}) {{
        labelNotBuilt(data.box);
      }} else if (data.type === {not_built_literal}) {{
        sayNotBuiltAt(data.x, data.y);
      }}
    }});
    previewFrame.addEventListener("load", function () {{
      handOnTheme();
      if (isRevealPending && showsPage(shownPhase)) reveal();
    }});
    show(JSON.parse({initial_state_literal}), previewLabel, previewPath);
    poll();
  </script>
</body>
</html>"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--port", type=int, required=True, help="Port to listen on (127.0.0.1)."
    )
    parser.add_argument(
        "--apps-file",
        type=Path,
        required=True,
        help="The app registry the inner service is registered in; its origin "
        "label is read from here on each request.",
    )
    parser.add_argument(
        "--inner-service",
        required=True,
        help="Name of the already-registered service to embed (reached at its "
        "registered label's sibling origin, derived in the page from location.host).",
    )
    parser.add_argument(
        "--title",
        required=True,
        help="What the frame shows, named in its window title.",
    )
    parser.add_argument(
        "--inner-path",
        default="/",
        help="The path the frame opens on the inner service (default: /).",
    )
    parser.add_argument(
        "--kind",
        type=FrameKind,
        choices=list(FrameKind),
        default=FrameKind.CHANGE,
        help="What the framed page is: a proposed change to an existing app "
        "(default), or an early UI sketch of a new app.",
    )
    parser.add_argument(
        "--chat-id",
        default=None,
        help="The chat the frame's answers go to (the chat that put it up): the "
        "confirming button sends its message there, and 'Request changes' brings it "
        "forward. Without it the frame carries no answers.",
    )
    parser.add_argument(
        "--phase-record",
        type=Path,
        default=None,
        help="Where the frame's phase is recorded while it shows anything but the framed "
        "page with its answers: a rebuild or a finalizing (the avatar and a line in their "
        "place), or a real app ready behind a sketch (the sketch, with 'Use the real app').",
    )
    args = parser.parse_args(argv)
    # The server's own module loads Flask and the theme library, which a caller that only
    # builds the page or names a constant here does not need.
    from agents_shared.preview_wrapper_app import serve

    serve(
        args.port,
        apps_file=args.apps_file,
        inner_service=args.inner_service,
        title=args.title,
        inner_path=args.inner_path,
        kind=args.kind,
        chat_id=args.chat_id,
        phase_record=args.phase_record,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
