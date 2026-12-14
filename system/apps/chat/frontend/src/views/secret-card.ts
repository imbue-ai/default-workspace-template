/**
 * The secret card: an agent asked the user for a credential through the
 * connect-external-service skill's `request_secret.py`, and the transcript renders
 * that tool call as a card with one password input per variable rather than a
 * "Tool: Bash" block. The values go straight from the inputs to the chat app
 * backend, which writes `data/.secrets/<file>.env` and tells the agent the file
 * and the variable names; nothing here keeps a value once the request resolves.
 *
 * Same seam as the permission card: `SecretCard` is the live component (it parses
 * the request, owns the inputs and the submit/decline requests, and hydrates a
 * request's status from the backend after a reload), and `renderSecretCard` is the
 * pure renderer it delegates to, which the tests drive directly.
 */

import m from "mithril";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { cardClass } from "@imbue/workspace-ui/src/components/Card";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import { FIELD_ERROR_CLASS, inputClass } from "@imbue/workspace-ui/src/components/Input";
import { postJson } from "@imbue/workspace-ui/src/models/http";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { describeRequestErrorKind, describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { FailureRemedies } from "@imbue/workspace-ui/src/components/FailureButtons";
import { getShellConnection } from "../shellConnection";
import type { ToolCall, ToolResultEvent } from "../models/Response";
import { mintMessageId, sendMessage } from "../models/Response";
import { describeSendFailure } from "./composer-failures";
import { plainFailureLinesOf, plainFailureSentence, shownFailureOfLines } from "./failure-lines";
import type { FailureLines } from "./failure-lines";
import { raiseFailureNotice } from "./MessageInput";
import type { SecretResolution } from "./message-classification";
import { isSecretRequestCall } from "./message-classification";
import { FIELD_PART } from "@imbue/workspace-ui/src/themes/parts";

/** The fields the request script echoes, parsed off the backend's structured
 *  `secret_request` field. */
export interface SecretRequestDetails {
  requestId: string;
  /** The `<file>` of `data/.secrets/<file>.env`, and the path itself. */
  file: string;
  envPath: string;
  variables: string[];
  /** Variables the file already holds that this request will overwrite. */
  overwrites: string[];
  rationale: string | null;
}

function asObject(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null ? (value as Record<string, unknown>) : null;
}

function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

/** The one place that knows the echoed object's field names. */
function detailsFromResponseObject(obj: Record<string, unknown>): SecretRequestDetails | null {
  if (typeof obj.request_id !== "string" || typeof obj.file !== "string") return null;
  return {
    requestId: obj.request_id,
    file: obj.file,
    envPath: typeof obj.env_path === "string" ? obj.env_path : `data/.secrets/${obj.file}.env`,
    variables: stringList(obj.variables),
    overwrites: stringList(obj.overwrites),
    rationale: typeof obj.rationale === "string" ? obj.rationale : null,
  };
}

/** Parse a filed secret request out of its tool result, or null when the call is
 *  not a secret request, errored, or carries no structured field (a transcript
 *  from an older backend), in which case the card shows its can't-read state. */
export function parseSecretRequest(
  toolCall: ToolCall,
  toolResult: ToolResultEvent | null,
): SecretRequestDetails | null {
  if (!isSecretRequestCall(toolCall)) return null;
  if (!toolResult || toolResult.is_error === true) return null;
  const structured = asObject(toolResult.secret_request);
  return structured === null ? null : detailsFromResponseObject(structured);
}

/** Whether this tool call is a secret request the chat app actually FILED (or one
 *  still in flight, which counts: that is when the user most needs to see it). A
 *  call the harness refused or the script failed produced no request and renders
 *  as the ordinary tool call it is. */
export function isFiledSecretRequest(toolCall: ToolCall, toolResult: ToolResultEvent | null): boolean {
  if (!isSecretRequestCall(toolCall)) return false;
  if (toolResult === null) return true;
  return parseSecretRequest(toolCall, toolResult) !== null;
}

// Status hydration
//
// The transcript's resolution notice is the primary signal, and a submit from this
// page flips the card at once. A page rebuilt after either has neither, so the
// card asks the backend once for the request's status; only a definitive answer
// is cached. A transient failure is asked again once its retry delay passes, not
// on the very next render: the failure's own redraw would otherwise be that
// render, and the card would fetch back to back for as long as the backend is down.

type StatusEntry =
  | { state: "loading" }
  | { state: "ready"; resolution: SecretResolution | null }
  | { state: "failed"; retryAtMs: number };

export const SECRET_STATUS_RETRY_DELAY_MS = 15_000;

function resolutionFromStatus(status: unknown): SecretResolution | null {
  return status === "stored" || status === "declined" || status === "superseded" ? status : null;
}

async function fetchStatusEntry(requestId: string): Promise<StatusEntry> {
  try {
    const response = await fetch(apiUrl(`/api/secret-requests/${encodeURIComponent(requestId)}`));
    if (response.ok) {
      const body = (await response.json()) as { status?: unknown };
      return { state: "ready", resolution: resolutionFromStatus(body.status) };
    }
    if (response.status === 404) {
      return { state: "ready", resolution: null };
    }
  } catch {
    // Network-level failure: fall through to the transient-failure entry.
  }
  return { state: "failed", retryAtMs: Date.now() + SECRET_STATUS_RETRY_DELAY_MS };
}

/** What a page knows of each request's status: the backend's answer, a verdict the
 *  page produced itself, and the lookups in flight or waiting to retry. */
export class SecretStatusCache {
  private readonly entries = new Map<string, StatusEntry>();

  /** The request's verdict as far as this page knows, or null while it is pending
   *  or not yet known; an unknown request is looked up in the background. */
  known(requestId: string): SecretResolution | null {
    const cached = this.entries.get(requestId);
    if (cached === undefined || (cached.state === "failed" && Date.now() >= cached.retryAtMs)) {
      this.entries.set(requestId, { state: "loading" });
      void this.hydrate(requestId);
      return null;
    }
    return cached.state === "ready" ? cached.resolution : null;
  }

  /** Record a verdict this page produced itself (a submit or decline), so the card
   *  flips before the notice's transcript round trip. */
  note(requestId: string, resolution: SecretResolution): void {
    this.entries.set(requestId, { state: "ready", resolution });
  }

  private async hydrate(requestId: string): Promise<void> {
    const entry = await fetchStatusEntry(requestId);
    this.entries.set(requestId, entry);
    if (entry.state === "failed") {
      // An idle page may not render again on its own; wake one render at the
      // retry time so the refetch actually happens.
      setTimeout(() => m.redraw(), SECRET_STATUS_RETRY_DELAY_MS);
    }
    m.redraw();
  }
}

/** The live cards' cache: one per page. */
export const secretStatusCache = new SecretStatusCache();

// Submit and decline

/** How a submit or decline ended: done, or the failure as the card tells it, with the route's name for the case. */
export type SecretAnswerOutcome =
  { readonly ok: true } | { readonly ok: false; readonly lines: FailureLines; readonly kind: string | null };

async function postAnswer(path: string, body: unknown, whatFailed: string): Promise<SecretAnswerOutcome> {
  try {
    await postJson<unknown>(apiUrl(path), body);
    return { ok: true };
  } catch (error) {
    const failure = describeRequestFailure(error);
    // The card's own Submit and Decline stay beside the failure, and are how it is tried again.
    return { ok: false, lines: plainFailureLinesOf(failure, whatFailed, { retry: "button" }), kind: failure.kind };
  }
}

export function submitSecret(requestId: string, values: Record<string, string>): Promise<SecretAnswerOutcome> {
  return postAnswer(
    `/api/secret-requests/${encodeURIComponent(requestId)}/submit`,
    { values },
    "These values couldn't be saved",
  );
}

export function declineSecret(requestId: string, note: string): Promise<SecretAnswerOutcome> {
  return postAnswer(
    `/api/secret-requests/${encodeURIComponent(requestId)}/decline`,
    note ? { note } : {},
    "This request couldn't be declined",
  );
}

/** The longest decline note the chat app takes. */
export const MAX_DECLINE_NOTE_LENGTH = 2000;

// The verdict a refusal for an already-answered request names, so the card turns to it.
const ANSWERED_VERDICT_BY_KIND: Readonly<Record<string, SecretResolution>> = {
  already_stored: "stored",
  already_declined: "declined",
};

/** Ask the chat's agent to file a request again that can no longer be answered. */
async function askAgentToRequestAgain(chatId: string, envPath: string): Promise<void> {
  const message = `Your request for the values in ${envPath} can't be answered any more. Please file the request again.`;
  try {
    await sendMessage(chatId, message, mintMessageId());
  } catch (error) {
    raiseFailureNotice(chatId, {
      describe: describeSendFailure,
      error,
      kind: describeRequestErrorKind(error),
    });
  }
}

// Rendering

/** The card's own state beyond the request: what the inputs hold and what the
 *  last submit or decline said. Owned by the live component. */
export interface SecretCardState {
  valueByVariable: Record<string, string>;
  /** Variables the user chose to see in plain text, to check what they typed. */
  isRevealedByVariable: Record<string, boolean>;
  note: string;
  isDeclining: boolean;
  isBusy: boolean;
  error: FailureLines | null;
  /** The request is gone, so the agent has to be asked to file it again. */
  isRequestGone: boolean;
}

export interface SecretCardHandlers {
  onValueInput: (variable: string, value: string) => void;
  onRevealToggle: (variable: string) => void;
  onNoteInput: (note: string) => void;
  onSubmit: () => void;
  onDeclineStart: () => void;
  onDeclineCancel: () => void;
  onDeclineConfirm: () => void;
  onAskAgain: () => void;
}

const CARD_CLASS = cardClass({ extra: "secret-request max-w-[560px] px-3.5 py-3" });

const VERDICT_COLOR: Record<SecretResolution, string> = {
  stored: "text-content-success",
  declined: "text-content-subtle",
  superseded: "text-content-subtlest",
};

function verdictLabel(resolution: SecretResolution): string {
  if (resolution === "stored") return "Stored";
  if (resolution === "declined") return "Declined";
  return "Replaced by a newer request";
}

function renderEyebrow(): m.Vnode {
  return m("div", { class: "secret-request-eyebrow flex items-center gap-1.5 type-caption text-content-subtle" }, [
    m.trust(icon("key", { size: 16, className: "secret-request-icon shrink-0" })),
    m("span", "Secret request"),
  ]);
}

function renderVerdict(resolution: SecretResolution): m.Vnode {
  const name = resolution === "stored" ? "check" : resolution === "declined" ? "close" : "alert";
  return m(
    "div",
    {
      class:
        `secret-request-verdict secret-request-verdict--${resolution} ` +
        `inline-flex shrink-0 items-center gap-1 type-caption font-bold ` +
        VERDICT_COLOR[resolution],
    },
    [
      m.trust(icon(name, { size: 16, className: "secret-request-verdict-icon shrink-0" })),
      m("span", verdictLabel(resolution)),
    ],
  );
}

function renderTitle(details: SecretRequestDetails): m.Vnode {
  return m("div", { class: "secret-request-title type-title text-content" }, `Store ${details.envPath}`);
}

function renderInputs(details: SecretRequestDetails, state: SecretCardState, handlers: SecretCardHandlers): m.Vnode {
  return m(
    "div",
    { class: "secret-request-inputs mt-2.5 flex flex-col gap-2" },
    details.variables.map((variable) => {
      const isRevealed = state.isRevealedByVariable[variable] ?? false;
      return m("label", { class: "flex flex-col gap-1 type-caption text-content-subtle" }, [
        m("span", { class: "secret-request-variable type-literal" }, variable),
        m("div", { class: "flex items-center gap-1.5" }, [
          m("input", {
            class: inputClass({ mono: true }),
            ...FIELD_PART,
            // Masked unless the user asks to check what they typed.
            type: isRevealed ? "text" : "password",
            value: state.valueByVariable[variable] ?? "",
            spellcheck: false,
            autocomplete: "off",
            "data-1p-ignore": "",
            "data-variable": variable,
            disabled: state.isBusy,
            oninput: (event: Event) => handlers.onValueInput(variable, (event.target as HTMLInputElement).value),
          }),
          m(
            Button,
            {
              variant: "ghost",
              sm: true,
              extra: "secret-request-reveal shrink-0",
              "aria-pressed": String(isRevealed),
              "aria-label": `${isRevealed ? "Hide" : "Show"} ${variable}`,
              disabled: state.isBusy,
              onclick: () => handlers.onRevealToggle(variable),
            },
            isRevealed ? "Hide" : "Show",
          ),
        ]),
      ]);
    }),
  );
}

function renderDeclineForm(state: SecretCardState, handlers: SecretCardHandlers): m.Vnode {
  return m("div", { class: "secret-request-decline mt-2.5 flex flex-col gap-2" }, [
    m("input", {
      class: inputClass(),
      ...FIELD_PART,
      type: "text",
      value: state.note,
      maxlength: MAX_DECLINE_NOTE_LENGTH,
      placeholder: "Optional note for the agent",
      disabled: state.isBusy,
      "data-e2e": "secret-decline-note",
      oninput: (event: Event) => handlers.onNoteInput((event.target as HTMLInputElement).value),
    }),
    m("div", { class: "flex items-center gap-2" }, [
      m(
        Button,
        { variant: "secondary", disabled: state.isBusy, onclick: () => handlers.onDeclineConfirm() },
        "Decline",
      ),
      m(Button, { variant: "ghost", disabled: state.isBusy, onclick: () => handlers.onDeclineCancel() }, "Back"),
    ]),
  ]);
}

/**
 * Pure renderer. Four states under one eyebrow:
 *   - Resolved (`resolution` non-null): a one-line receipt with the verdict, and the
 *     decline note when the transcript carried one.
 *   - Pending and parsed: the rationale as the agent's claim, the target file, a note
 *     naming the variables a submit overwrites, the password inputs, Submit and Decline.
 *   - Pending and unparsed: waiting for the request to register, or an honest can't-read
 *     line for a transcript recorded by an older backend.
 */
export function renderSecretCard(
  details: SecretRequestDetails | null,
  resolution: SecretResolution | null,
  note: string | null,
  hasResult: boolean,
  state: SecretCardState,
  handlers: SecretCardHandlers,
): m.Vnode {
  if (resolution !== null) {
    return m("div", { class: CARD_CLASS }, [
      renderEyebrow(),
      m("div", { class: "secret-request-receipt mt-2.5 flex items-center gap-2" }, [
        m(
          "div",
          { class: "secret-request-receipt-title min-w-0 truncate type-title text-content" },
          details ? details.envPath : "Secret request",
        ),
        renderVerdict(resolution),
      ]),
      note ? m("div", { class: "secret-request-note mt-1.5 type-caption text-content-subtle" }, note) : null,
    ]);
  }

  if (details === null) {
    return m("div", { class: CARD_CLASS }, [
      renderEyebrow(),
      m(
        "div",
        { class: "secret-request-status mt-2 type-body text-content-subtle" },
        hasResult
          ? "Couldn't read this request. Ask the agent to request it again."
          : "Waiting for the request to register…",
      ),
    ]);
  }

  const canSubmit =
    !state.isBusy && details.variables.every((variable) => (state.valueByVariable[variable] ?? "") !== "");
  return m("div", { class: CARD_CLASS }, [
    renderEyebrow(),
    m("div", { class: "secret-request-body mt-2.5 flex flex-col gap-1" }, [
      renderTitle(details),
      details.rationale
        ? m("div", { class: "secret-request-reason type-caption text-content-subtle" }, details.rationale)
        : null,
      details.overwrites.length > 0
        ? m(
            "div",
            { class: "secret-request-overwrites type-caption text-content-warning" },
            `Replaces the existing ${details.overwrites.join(", ")}.`,
          )
        : null,
      m(
        "div",
        { class: "secret-request-privacy type-caption text-content-subtlest" },
        "Stored on this workspace's disk for its programs to use; the agent never sees the values.",
      ),
    ]),
    state.isDeclining ? renderDeclineForm(state, handlers) : renderInputs(details, state, handlers),
    state.error
      ? m("div", { class: "mt-2 flex flex-col gap-1" }, [
          m("div", { class: `secret-request-error ${FIELD_ERROR_CLASS}` }, plainFailureSentence(state.error)),
          m("div", { class: "type-caption text-content-subtle" }, m(SeeDetails, { details: state.error.details })),
          m("div", { class: "flex flex-wrap items-center gap-2" }, [
            // A request that is gone is answered by asking for it again, which leads; otherwise the card's own
            // Submit is the way to try again, and the remedies follow it.
            state.isRequestGone
              ? m(
                  Button,
                  { variant: "primary", sm: true, onclick: () => handlers.onAskAgain() },
                  "Ask the agent again",
                )
              : null,
            m(FailureRemedies, {
              connection: getShellConnection(),
              failure: shownFailureOfLines(state.error),
              sm: true,
              variant: "secondary",
            }),
          ]),
        ])
      : null,
    state.isDeclining
      ? null
      : m("div", { class: "secret-request-actions mt-3 flex items-center gap-2.5" }, [
          m(Button, { variant: "primary", disabled: !canSubmit, onclick: () => handlers.onSubmit() }, "Submit"),
          m(Button, { variant: "ghost", disabled: state.isBusy, onclick: () => handlers.onDeclineStart() }, "Decline"),
        ]),
  ]);
}

/** The live card: parses the request once per render, owns the inputs and the
 *  in-flight submit or decline, and flips itself the moment the backend answers. */
export function SecretCard(): m.Component<{
  toolCall: ToolCall;
  toolResult: ToolResultEvent | null;
  /** The transcript's verdict for this request, or null while it is pending. */
  resolution: SecretResolution | null;
  /** The decline note the transcript carried, when it did. */
  note: string | null;
  /** The chat whose agent filed the request, for asking it to file one again. */
  chatId: string;
}> {
  const state: SecretCardState = {
    valueByVariable: {},
    isRevealedByVariable: {},
    note: "",
    isDeclining: false,
    isBusy: false,
    error: null,
    isRequestGone: false,
  };

  async function run(
    requestId: string,
    action: () => Promise<SecretAnswerOutcome>,
    verdict: SecretResolution,
  ): Promise<void> {
    state.isBusy = true;
    state.error = null;
    state.isRequestGone = false;
    m.redraw();
    const outcome = await action();
    state.isBusy = false;
    if (outcome.ok) {
      // The values are done with: drop them the moment the backend has them.
      state.valueByVariable = {};
      secretStatusCache.note(requestId, verdict);
    } else {
      const answered = outcome.kind === null ? undefined : ANSWERED_VERDICT_BY_KIND[outcome.kind];
      if (answered !== undefined) {
        // Someone answered it already (another window): the card shows how.
        state.valueByVariable = {};
        secretStatusCache.note(requestId, answered);
      }
      state.error = outcome.lines;
      state.isRequestGone = outcome.kind === "request_gone";
    }
    m.redraw();
  }

  return {
    view(vnode) {
      const { toolCall, toolResult, resolution, note, chatId } = vnode.attrs;
      const details = parseSecretRequest(toolCall, toolResult);
      const effectiveResolution = resolution ?? (details ? secretStatusCache.known(details.requestId) : null);
      const handlers: SecretCardHandlers = {
        onValueInput: (variable, value) => {
          state.valueByVariable[variable] = value;
        },
        onRevealToggle: (variable) => {
          state.isRevealedByVariable[variable] = !(state.isRevealedByVariable[variable] ?? false);
        },
        onNoteInput: (value) => {
          state.note = value;
        },
        onSubmit: () => {
          if (details === null) return;
          void run(details.requestId, () => submitSecret(details.requestId, { ...state.valueByVariable }), "stored");
        },
        onDeclineStart: () => {
          state.isDeclining = true;
        },
        onDeclineCancel: () => {
          state.isDeclining = false;
        },
        onDeclineConfirm: () => {
          if (details === null) return;
          void run(details.requestId, () => declineSecret(details.requestId, state.note.trim()), "declined");
        },
        onAskAgain: () => {
          if (details === null) return;
          state.error = null;
          state.isRequestGone = false;
          void askAgentToRequestAgain(chatId, details.envPath);
        },
      };
      return renderSecretCard(details, effectiveResolution, note, toolResult !== null, state, handlers);
    },
  };
}
