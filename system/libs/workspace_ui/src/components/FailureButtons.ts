import m from "mithril";
import {
  ASK_AGENT_TO_FIX_LABEL,
  ASKING_AN_AGENT_LABEL,
  REPORT_A_BUG_LABEL,
  askAgentToFix,
  failureButtonVariant,
} from "../app_contract";
import type {
  AgentFixRequest,
  FailureStateAction,
  PageFailureState,
  ReportedFailure,
  ShellConnection,
  ShownFailure,
} from "../app_contract";
import { Button } from "./Button";
import type { ButtonOptions, ButtonVariant } from "./Button";
import { SeeDetails } from "./SeeDetails";

/**
 * What a failure in a framed app page offers, through the shell that frames the page: "Ask an agent to fix this"
 * sends the failure to an agent as its task, and "Report a bug" opens Imbue Studio's bug report with the failure
 * attached. Each button renders nothing where it could not work; it reads the connection at render time, so the page
 * redraws when a handshake arrives (as every page does). ``FailureRemedies`` draws what a failure that owes help gets
 * by default, and ``FailureState`` is the in-page failure state every app shows for a render that failed. A refused
 * ask is the shell's to tell: it toasts it.
 *
 * Keep every utility name a contiguous literal.
 */

type FailureConnection = Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug">;

interface FailureButtonOptions extends Pick<ButtonOptions, "sm" | "extra"> {
  readonly variant?: ButtonVariant;
}

export interface AskAgentToFixButtonAttrs extends FailureButtonOptions {
  /** The page's connection; null before it connects. */
  readonly connection: Pick<ShellConnection, "hasShell" | "askAgent"> | null;
  readonly failure: AgentFixRequest;
  /** The button's words where the request names what the agent is to do ("Ask an agent to rebuild it"). */
  readonly label?: string;
}

/** Nothing without a shell (a page opened on its own, a share visitor holding only this app): nothing can carry the
 *  ask. Pressed, it reads "Asking an agent…" and stays disabled until the shell says the chat's window opened or the
 *  ask failed, which the shell toasts. */
export const AskAgentToFixButton: m.ClosureComponent<AskAgentToFixButtonAttrs> = () => {
  let isAsking = false;

  async function ask(attrs: AskAgentToFixButtonAttrs): Promise<void> {
    if (attrs.connection === null || isAsking) return;
    isAsking = true;
    await askAgentToFix(attrs.connection, attrs.failure);
    isAsking = false;
    m.redraw();
  }

  return {
    view(vnode) {
      const { connection, variant, sm, extra, label } = vnode.attrs;
      if (connection === null || !connection.hasShell()) return null;
      return m(
        Button,
        {
          variant,
          sm,
          extra: `ask-agent-to-fix ${extra ?? ""}`.trim(),
          disabled: isAsking,
          onclick: () => void ask(vnode.attrs),
        },
        isAsking ? ASKING_AN_AGENT_LABEL : (label ?? ASK_AGENT_TO_FIX_LABEL),
      );
    },
  };
};

export interface ReportBugButtonAttrs extends FailureButtonOptions {
  /** The page's connection; null before it connects. */
  readonly connection: Pick<ShellConnection, "canReportBug" | "reportBug"> | null;
  /** The failure on screen: its sentence and what its "See details" holds, which the report carries. */
  readonly failure: ReportedFailure;
}

/** Nothing unless the shell's handshake said Imbue Studio opens a bug report here. */
export const ReportBugButton: m.Component<ReportBugButtonAttrs> = {
  view(vnode) {
    const { connection, failure, variant, sm, extra } = vnode.attrs;
    if (connection === null || !connection.canReportBug()) return null;
    return m(
      Button,
      {
        variant,
        sm,
        iconStart: "bug",
        extra: `report-bug ${extra ?? ""}`.trim(),
        onclick: () => connection.reportBug(failure),
      },
      REPORT_A_BUG_LABEL,
    );
  },
};

export interface FailureRemediesAttrs extends FailureButtonOptions {
  /** The page's connection; null before it connects. */
  readonly connection: FailureConnection | null;
  /** The failure on screen. */
  readonly failure: ShownFailure;
  /** Offer no agent: the ask would go through what failed (the chat app's own server not answering). */
  readonly isAgentWithheld?: boolean;
  /** What the agent is asked, where that is more than the failure's own sentence and details. */
  readonly request?: AgentFixRequest;
  /** The ask button's words where ``request`` names what the agent is to do. */
  readonly askLabel?: string;
}

/** What a failure that owes help offers by default: "Ask an agent to fix this" while a shell frames the page, or
 *  "Report a bug" in its place where the surface withholds the agent and the shell's handshake said Imbue Studio opens
 *  a bug report. Without a shell nothing can carry either, so nothing is offered; nothing either for a failure that
 *  owes none, whose surface offers its own remedy. */
export const FailureRemedies: m.Component<FailureRemediesAttrs> = {
  view(vnode) {
    const { connection, failure, isAgentWithheld, request, askLabel, variant, sm, extra } = vnode.attrs;
    if (!failure.isHelpOwed) return null;
    const options = { variant, sm, extra };
    if (isAgentWithheld !== true && connection !== null && connection.hasShell()) {
      return m(AskAgentToFixButton, {
        ...options,
        connection,
        failure: request ?? { whatFailed: failure.message, details: failure.details },
        label: askLabel,
      });
    }
    return m(ReportBugButton, {
      ...options,
      connection,
      failure: { message: failure.message, details: failure.details },
    });
  },
};

export interface FailureStateAttrs extends PageFailureState {
  /** The page's connection; null before it connects. */
  readonly connection: FailureConnection | null;
  /** Places it and carries its marker, as ``emptyState``'s ``extra`` does. */
  readonly extra?: string;
}

const PAGE_STATE_CLASS = "failure-state flex flex-col items-center gap-1 text-center";
// The page-sized state that is the whole page: as tall as the window, its content centred in it.
const WINDOW_STATE_CLASS =
  "failure-state failure-state--window flex min-h-dvh flex-col items-center justify-center gap-1 p-6 text-center";
// A container, so a narrow one (a sidebar, a column) stacks the buttons full width and lets their words wrap.
const INLINE_STATE_CLASS =
  "failure-state failure-state--inline @container flex w-full flex-col items-start gap-1 text-left";
const PAGE_ACTIONS_CLASS = "failure-state-actions mt-3 flex flex-wrap justify-center gap-2 empty:hidden";
const INLINE_ACTIONS_CLASS =
  "failure-state-actions mt-1 flex flex-wrap gap-2 empty:hidden @max-[280px]:w-full @max-[280px]:flex-col " +
  "@max-[280px]:*:h-auto @max-[280px]:*:min-h-control-sm @max-[280px]:*:py-1 @max-[280px]:*:whitespace-normal";

/**
 * The in-page failure state: what a page, a pane, a list or a section shows when what it was to show could not load.
 * One sentence, its "See details", the surface's own ways out (``action``: "Try again", "Start", "Reload", then any
 * ``moreActions``) and the remedies of a failure that owes help (``FailureRemedies``), in one row. Page-sized it is ``emptyState``'s sibling, centred in the
 * space it fills; ``inline`` is the same inside a section, left-aligned at caption size. Its first button is primary
 * and the rest secondary: the way out leads where there is one, else the remedy does; ``onInverse`` takes the dark
 * surface's pair (``primary-inverse``, ``secondary-inverse``). A page without Mithril draws the same with
 * ``mountFailureState`` from the app contract module.
 */
export const FailureState: m.Component<FailureStateAttrs> = {
  view(vnode) {
    const {
      connection,
      failure,
      request,
      askLabel,
      action,
      moreActions,
      inline,
      fillsWindow,
      isAgentWithheld,
      onInverse,
      extra,
    } = vnode.attrs;
    const isInline = inline === true;
    const isOnInverse = onInverse === true;
    const waysOut = [...(action === undefined || action === null ? [] : [action]), ...(moreActions ?? [])];
    const stateClass = isInline ? INLINE_STATE_CLASS : fillsWindow === true ? WINDOW_STATE_CLASS : PAGE_STATE_CLASS;
    return m("div", { class: `${stateClass} ${extra ?? ""}` }, [
      m(
        "p",
        {
          class: `${isInline ? "failure-state-message type-caption" : "failure-state-message max-w-[480px] type-body"} ${
            isOnInverse ? "text-content-inverse" : "text-content-subtle"
          }`,
        },
        failure.message,
      ),
      m(SeeDetails, { details: failure.details, onInverse: isOnInverse }),
      m("div", { class: isInline ? INLINE_ACTIONS_CLASS : PAGE_ACTIONS_CLASS }, [
        waysOut.map((wayOut, index) => wayOutButton(wayOut, index === 0, isOnInverse)),
        m(FailureRemedies, {
          connection,
          failure,
          isAgentWithheld,
          request,
          askLabel,
          sm: true,
          variant: failureButtonVariant(waysOut.length === 0, isOnInverse),
        }),
      ]),
    ]);
  },
};

function wayOutButton(action: FailureStateAction, isFirst: boolean, isOnInverse: boolean): m.Vnode {
  return m(
    Button,
    {
      variant: failureButtonVariant(isFirst, isOnInverse),
      sm: true,
      extra: "failure-state-action",
      onclick: action.onclick,
    },
    action.label,
  );
}
