/**
 * The provider chooser and its sign-in screens.
 *
 * Two dialogs collapsed into one component, because this flow has no router: the lane rows
 * are the entry screen, and picking a row swaps the same panel to the sign-in body with a
 * back chevron in the header. Its chrome is the workspace's own -- the modal shell's overlay
 * and card, the shared Button and Input, the floating-menu recipe for the key picker -- and
 * `providerSignInStyles.ts` holds only what is particular to this flow.
 *
 * What each mode renders:
 *
 *   chooser    the lane rows, or as the first run's "Add another AI" the lanes as tiles (`laneTile.ts`)
 *   relay      "Finish in your browser": the desktop app opened the page and relays its callback
 *   menu       a lane's method, plus "Other ways to sign in" under it
 *   steps      one browser method, as the numbered 1-2 sequence
 *   apiKey     one paste method: pick a provider, paste the key
 *   verifying  the spinner screen
 *   success    a sign-in that has something to say about itself, with a Done footer
 *
 * A browser sign-in first goes to the minds desktop app, which opens the page and relays the
 * provider's callback into this workspace. When no desktop app answers, the chooser falls back to
 * a way in that needs no relay. Those ways stay one click away while the browser is out, and after
 * a sign-in fails, so a browser that never comes back is never a dead end.
 *
 * A chrome that said beforehand that it relays no sign-in (Imbue Studio in a browser) is asked
 * nothing: the chooser goes straight to a way in that needs no relay, and opens that sign-in's
 * page itself (`openPendingTab`).
 *
 * Two shapes worth knowing about:
 *
 *   * there is no `Runs on <harness>` picker -- provider -> harness is fixed in V1, so the
 *     header states it as a fact rather than offering it as a choice;
 *   * `code_then_wait` (OpenAI's device flow) runs the other way round from a paste flow: it
 *     shows a code you carry to the browser rather than taking one back, so its step 2 is a
 *     code plus a Copy button.
 *
 * Which shape a method uses comes from the server, so nothing here knows what a harness is.
 */

import m from "mithril";
import { peopleGlyph } from "../glyphs";

import { Button, buttonClass, buttonPartAttrs } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { icon, spinnerIcon, warningIcon } from "@imbue/workspace-ui/src/components/icons";
import { inputClass } from "@imbue/workspace-ui/src/components/Input";
import { MODAL_OVERLAY_CLASS } from "@imbue/workspace-ui/src/components/Modal";
import { backdropDismissAttrs } from "@imbue/workspace-ui/src/components/modalBackdrop";
import { Dropdown } from "@imbue/workspace-ui/src/components/dropdown";
import { renderMarkdown } from "../markdown";
import { providerMark } from "./providerMarks";
import { removeAccountDialog } from "./removeAccountDialog";
import { toastChatFailure } from "../chatToasts";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { FailureRemedies, FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import { failureSentence } from "@imbue/workspace-ui/src/models/failure";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { getShellConnection } from "../shellConnection";
import { plainFailureLines, plainFailureSentence } from "./failure-lines";
import * as css from "./providerSignInStyles";
import { laneTile } from "./laneTile";
import type { Lane, LaneMethod, ProviderAccount, UnpickableReason } from "../models/Providers";
import {
  abortFlow,
  areLanesLoaded,
  clearFlow,
  deleteAccount,
  getAccounts,
  getFlow,
  getLanes,
  getUnpickableAccount,
  isPickingAccount,
  isRoomChoiceOffered,
  pickRoom,
  loadLanesAndAccountsWithRetry,
  pickAccount,
  requestLanes,
  takeChooserAccountId,
  takeChooserLaneId,
  takeChooserSignInTab,
  startFlow,
  submitCode,
  submitKey,
} from "../models/Providers";
import { FIELD_PART, partAttrs } from "@imbue/workspace-ui/src/themes/parts";
import {
  type PendingTab,
  type RelayAnswer,
  isProviderRelayDeclined,
  requestProviderRelay,
} from "../models/providerRelay";

export interface ProviderChooserModalAttrs {
  onDismiss: () => void;
  /** Opened from the first run's provider page: a white card over the page's cream wash, in place of the workspace's
   *  look. With an account connected there, its lane list is the page's "Add another AI". */
  isFirstRun?: boolean;
}

/** The lane list's title when the first run's provider page opens it to connect one more: the page lists the
 *  accounts, so the dialog lists the lanes alone, under `MULTIPLE_SUBSCRIPTIONS_LINE`. */
export const ADD_ANOTHER_AI_TITLE = "Add another AI";
export const MULTIPLE_SUBSCRIPTIONS_LINE =
  "Studio supports multiple subscriptions — even from the same provider. You can seamlessly switch between " +
  "providers mid-conversation.";

type Mode = "chooser" | "relay" | "menu" | "steps" | "apiKey";

/** How starting a sign-in and handing its page to the desktop app ended. */
type HandOff = "relaying" | "not_relaying" | "stood_down";

/** The paste step's label: a relayed sign-in finishes by itself, and neither side can tell in
 *  advance whether the browser will end on a code instead. */
export const PASTE_STEP_LABEL = "If the page shows a code, paste it here";

/** How many sign-ins in a row may draw a callback port that is taken before the chooser stops
 *  asking the desktop app and signs in without it. */
export const MAX_SIGN_IN_PORT_DRAWS = 3;

/** Open a blank tab now, for a page whose address comes later; null when the browser refuses one. A browser
 *  opens a tab only while the click that asked for it still counts, and a sign-in's page is known seconds later. */
export function openPendingTab(view: Pick<Window, "open">): PendingTab | null {
  const tab = view.open("", "_blank");
  if (tab === null) return null;
  // The sign-in's page is another site's, which gets no handle on this one.
  tab.opener = null;
  return {
    show: (url) => tab.location.replace(url),
    close: () => tab.close(),
  };
}

function isPaste(candidate: LaneMethod): boolean {
  return candidate.shape === "paste";
}

/** The way into a lane that needs no relay and no pasted key, for a browser-only sign-in that
 *  nothing will relay; null when the lane has none. */
function relaylessFallback(candidate: Lane): LaneMethod | null {
  return candidate.methods.find((each) => each.shape !== "browser" && !isPaste(each)) ?? null;
}

/** The method a sign-in asked for starts with: a browser-only one that nothing will relay would only be started
 *  to be thrown away for the lane's fallback, so it goes straight to that. */
function methodToStart(lane: Lane, requested: LaneMethod, isNothingRelaying: boolean): LaneMethod {
  return requested.shape === "browser" && isNothingRelaying ? (relaylessFallback(lane) ?? requested) : requested;
}

/** The tab for the page of a sign-in the chooser is about to be opened on (`ProviderChooserIntent.signInTab`),
 *  opened by the click that opens the chooser: the chooser loads its lanes before it starts that sign-in, by when
 *  the click no longer counts. Null under a chrome that relays, and for a sign-in that has no page. */
export function openSignInTab(lane: Lane, requested: LaneMethod = lane.methods[0]): PendingTab | null {
  if (!isProviderRelayDeclined() || isPaste(methodToStart(lane, requested, true))) return null;
  return openPendingTab(window);
}

/** `openSignInTab` for signing an account in again; null while the account or its lane is not loaded. */
export function openReauthTab(accountId: string): PendingTab | null {
  const account = getAccounts().find((candidate) => candidate.id === accountId);
  const lane = account === undefined ? undefined : getLanes().find((candidate) => candidate.id === account.lane);
  if (account === undefined || lane === undefined) return null;
  return openSignInTab(
    lane,
    lane.methods.find((candidate) => candidate.id === account.reauth_method),
  );
}

/** Ask for the lanes `openReauthTab` goes by, ahead of its click: a page loads them only with a chooser, and the
 *  click that opens its first one must already know the account's. Nothing under a chrome that relays, where that
 *  click opens no tab. Idempotent, for the view that draws the click's control. */
export function prepareReauthTab(): void {
  if (isProviderRelayDeclined()) requestLanes();
}

/** The loopback port a sign-in page's `redirect_uri` calls back to, or null when it names none. */
function callbackPort(relayUrl: string): string | null {
  try {
    const redirect = new URL(relayUrl).searchParams.get("redirect_uri");
    return redirect === null ? null : new URL(redirect).port;
  } catch {
    return null;
  }
}

/** The chooser's last scroll offset, so a drill-in and back lands where you were. The
 *  chooser's DOM unmounts while a sign-in is up, so this outlives it at module scope. */
let savedScroll = 0;

/** The word beside an account the chooser refuses, and the style it reads in: only the one the
 *  caller is leaving because it failed or its plan ran out is bad news. */
const UNPICKABLE_NOTES: Record<UnpickableReason, { text: string; class: string }> = {
  failing: { text: "Not working", class: css.ACCOUNT_FAILING_NOTE },
  limited: { text: "Limit reached", class: css.ACCOUNT_FAILING_NOTE },
  current: { text: "Current", class: css.ACCOUNT_NEUTRAL_NOTE },
};

export function ProviderChooserModal(): m.Component<ProviderChooserModalAttrs> {
  let mode: Mode = "chooser";
  let lane: Lane | null = null;
  let method: LaneMethod | null = null;
  /** True when this screen was entered straight from the chooser, so back returns there
   *  rather than to a menu that was never shown. */
  let cameFromChooser = false;
  let codeInput = "";
  let keyInput = "";
  let keyProvider: string | null = null;
  let error: ChooserFailure | null = null;
  // Why the providers and accounts couldn't be loaded, kept apart from a failed action's ``error`` because only this
  // one is answered by loading again.
  let loadError: ChooserFailure | null = null;
  let busy = false;
  let reauthAccountId: string | null = null;
  let confirmingDelete: string | null = null;
  let activeStep: 1 | 2 = 1;
  let copied: "" | "link" | "code" = "";
  let copyFailed = false;
  // Set once a credential has been handed over and we are waiting on the verdict. The
  // request itself returns long before the answer does -- the server hands the code to the
  // CLI and the harness's own probe decides, which the client learns from a later poll --
  // so `busy` alone leaves a gap where the flow is still pending and nothing marks it. That
  // gap rendered the menu again, which read as being bounced back to the start.
  let awaitingVerdict = false;
  // The page is being handed to the desktop app, which has yet to answer.
  let isOpeningBrowser = false;
  // Set once the desktop app cannot relay, or no callback port the sign-ins draw comes free, so
  // this chooser stops offering sign-ins that need a relay.
  let isRelayUnavailable = false;
  // Bumped by every `begin`, so a request that has been superseded can tell and stand down.
  let generation = 0;
  // Bumped by every ask to the desktop app. The ack has one slot, so a newer ask settles an older
  // one as unavailable, which is not the desktop app's answer.
  let relayAsk = 0;
  // Why the chooser moved the user to another way of signing in, shown above it.
  let notice: string | null = null;

  function reset(): void {
    mode = "chooser";
    lane = null;
    method = null;
    cameFromChooser = false;
    codeInput = "";
    keyInput = "";
    keyProvider = null;
    error = null;
    reauthAccountId = null;
    confirmingDelete = null;
    activeStep = 1;
    copied = "";
    copyFailed = false;
    awaitingVerdict = false;
    isOpeningBrowser = false;
    notice = null;
    clearFlow();
  }

  /** Whether nothing will relay a sign-in: the chrome said beforehand that it relays none, or answered so, or no
   *  callback port came free. */
  function isNothingRelaying(): boolean {
    return isRelayUnavailable || isProviderRelayDeclined();
  }

  /** A lane's methods this page can offer: a browser-only sign-in needs a relay. */
  function offeredMethods(candidate: Lane): LaneMethod[] {
    return candidate.methods.filter((each) => !(isNothingRelaying() && each.shape === "browser"));
  }

  /** Hand a started flow's page to the desktop app; its answer, or null when a newer ask took its
   *  place before it was answered. */
  async function relay(url: string, flowId: string): Promise<RelayAnswer | null> {
    relayAsk += 1;
    const ask = relayAsk;
    const answer = await requestProviderRelay(url, flowId);
    if (ask !== relayAsk) return null;
    if (answer === "unavailable") isRelayUnavailable = true;
    return answer;
  }

  async function copyToClipboard(value: string, kind: "link" | "code"): Promise<void> {
    try {
      await navigator.clipboard.writeText(value);
      copied = kind;
      copyFailed = false;
      // Copying the link is taking step 1, so the highlight moves on to the code.
      if (kind === "link") activeStep = 2;
    } catch {
      // Insecure context or a denied permission -- reveal the raw value instead, so the
      // user is never left without a way to reach the page by hand.
      copied = "";
      copyFailed = true;
    }
    m.redraw();
  }

  /** Start the chosen sign-in and hand its page to the desktop app. Claude's CLI draws its callback
   *  port at random, so when something on the user's machine already answers on the one it drew,
   *  starting the sign-in again draws a fresh one, up to `MAX_SIGN_IN_PORT_DRAWS` ports in all.
   *  Whether the desktop app is relaying the sign-in, or `stood_down` when `begin` must stop: a
   *  newer attempt took over, or the user left the lane. */
  async function startAndHandToDesktop(
    chosen: Lane,
    chosenMethod: LaneMethod,
    options: { accountId?: string; isRelaySkipped?: boolean },
    attempt: number,
  ): Promise<HandOff> {
    const takenPorts = new Set<string>();
    for (let portDraw = 1; ; portDraw += 1) {
      const isLive = await startFlow(chosen.id, chosenMethod.id, options.accountId);
      // A start a newer one overtook (here, or in a chooser opened since this one closed) has
      // nothing left of its own to hand over or end.
      if (attempt !== generation || !isLive) return "stood_down";
      // Back and Close clear the lane without superseding this attempt, and the sign-in just
      // started is then nobody's.
      if (lane !== chosen) {
        abortFlow();
        return "stood_down";
      }
      const started = getFlow();
      if (started === null || started.relay_url === null || isNothingRelaying() || options.isRelaySkipped)
        return "not_relaying";
      const port = callbackPort(started.relay_url);
      // A CLI that listens on a fixed port (codex) lands on the taken one again; asking again is futile.
      if (port !== null && takenPorts.has(port)) {
        isRelayUnavailable = true;
        return "not_relaying";
      }
      isOpeningBrowser = true;
      m.redraw();
      const answer = await relay(started.relay_url, started.flow_id);
      if (attempt !== generation) return "stood_down";
      isOpeningBrowser = false;
      if (lane !== chosen) return "stood_down";
      if (answer === "port_taken") {
        if (port !== null) takenPorts.add(port);
        if (portDraw < MAX_SIGN_IN_PORT_DRAWS) continue;
        isRelayUnavailable = true;
      }
      return answer === "relaying" ? "relaying" : "not_relaying";
    }
  }

  /** Open a lane's method. `fromChooser` decides where back goes. */
  async function begin(
    chosen: Lane,
    requested: LaneMethod,
    options: {
      fromChooser: boolean;
      accountId?: string;
      notice?: string;
      isRelaySkipped?: boolean;
      /** Set by a click that asks for the sign-in, which is when the browser lets a tab be opened. */
      isFromClick?: boolean;
      /** The tab the click that opened the chooser on this sign-in opened for its page. */
      signInTab?: PendingTab | null;
    },
  ): Promise<void> {
    const chosenMethod = methodToStart(chosen, requested, isNothingRelaying());
    // Under a chrome that relays nothing, nobody else opens the sign-in's page for the user.
    const ownTab =
      options.signInTab ??
      (options.isFromClick === true && isProviderRelayDeclined() && !isPaste(chosenMethod)
        ? openPendingTab(window)
        : null);
    lane = chosen;
    method = chosenMethod;
    cameFromChooser = options.fromChooser;
    mode = isPaste(chosenMethod) ? "apiKey" : chosen.methods.length > 1 && options.fromChooser ? "menu" : "steps";
    error = null;
    activeStep = 1;
    copied = "";
    copyFailed = false;
    codeInput = "";
    keyInput = "";
    awaitingVerdict = false;
    reauthAccountId = options.accountId ?? null;
    isOpeningBrowser = false;
    notice = options.notice ?? null;
    keyProvider = chosen.key_providers.length === 1 ? chosen.key_providers[0].provider_id : null;
    // A terminal lane spends seconds spawning a CLI and scraping its first screen, so it
    // gets the waiting screen. A paste lane has nothing to wait for -- minting a folder
    // takes milliseconds -- so showing one would be a flash of a spinner between the click
    // and a form that was always going to be there. Render the form and let the mint land
    // behind it; the Save button needs the flow, and it cannot be clicked that fast.
    busy = !isPaste(chosenMethod);
    // Which attempt this is. Two lanes clicked in quick succession both run this function, and
    // the second stamps the screen before the first's request resolves -- so without a
    // generation check the loser's `catch` writes "that didn't work" over the winner's screen,
    // and its `finally` clears a `busy` the winner is still relying on.
    generation += 1;
    const attempt = generation;
    m.redraw();
    let fallback: LaneMethod | null = null;
    let pageUrl: string | null = null;
    try {
      const handOff = await startAndHandToDesktop(chosen, chosenMethod, options, attempt);
      if (handOff === "stood_down") return;
      if (handOff === "relaying") {
        mode = "relay";
      } else if (chosenMethod.shape === "browser") {
        // This sign-in cannot finish without the relay, so it gives way to one that can.
        fallback = relaylessFallback(chosen);
      } else {
        pageUrl = getFlow()?.url ?? null;
      }
    } catch (e) {
      if (attempt !== generation) return;
      error = signInFailure(e);
    } finally {
      if (ownTab !== null) {
        if (pageUrl !== null && attempt === generation) {
          ownTab.show(pageUrl);
          // Opening the page is the first step, and it is taken.
          activeStep = 2;
        } else {
          ownTab.close();
        }
      }
      if (attempt === generation) {
        busy = false;
        m.redraw();
      }
    }
    if (fallback !== null && attempt === generation) {
      await begin(chosen, fallback, { ...options, signInTab: null });
    }
  }

  /** Run a credential handover. `holdUntilVerdict` keeps the waiting screen up after the
   *  request returns, for the flows whose answer arrives on a later poll rather than in the
   *  response body. */
  async function send(
    action: () => Promise<void>,
    holdUntilVerdict = false,
    describe: (e: unknown) => ChooserFailure = signInFailure,
  ): Promise<void> {
    busy = true;
    error = null;
    if (holdUntilVerdict) awaitingVerdict = true;
    m.redraw();
    try {
      await action();
    } catch (e) {
      error = describe(e);
      awaitingVerdict = false;
    } finally {
      busy = false;
      m.redraw();
    }
  }

  /** Remove ``account``. A failure is a toast naming it; the account's remove button, still in the dialog, is how it
   *  is tried again. */
  async function removeAccount(account: ProviderAccount): Promise<void> {
    busy = true;
    m.redraw();
    try {
      await deleteAccount(account.id);
    } catch (e) {
      toastChatFailure(
        plainFailureLines(e, `Couldn't remove "${account.label}"`, {
          notAnswered: `The workspace didn't answer, so "${account.label}" may not have been removed.`,
          retry: "button",
        }),
      );
    } finally {
      busy = false;
      m.redraw();
    }
  }

  /** Back: a deep screen returns to the menu, an entry screen to the chooser. */
  function back(): void {
    abortFlow();
    if (mode === "menu" || mode === "relay" || cameFromChooser || lane === null) {
      reset();
      m.redraw();
      return;
    }
    const owner = lane;
    const primary = owner.methods[0];
    // Carry the account through. Backing out of an alternate method is still that account's
    // re-auth: dropping the id here silently turns it into a MINT, so the user finishes the
    // sign-in, gets a second row for the same provider, and the account they were trying to
    // revive is still dead along with every chat bound to it.
    void begin(owner, primary, { fromChooser: true, accountId: reauthAccountId ?? undefined });
  }

  /** Offer this lane's ways in that need no relay: the code steps for the live Claude sign-in,
   *  whose pasted code the CLI still takes, or a fresh sign-in that is not handed to the desktop app. `why` is
   *  shown above them when the chooser moved the user there itself. */
  function signInAnotherWay(current: Lane, options: { why?: string; isFromClick?: boolean } = {}): void {
    const flow = getFlow();
    if (flow !== null && flow.status.state === "pending" && flow.shape === "url_then_code") {
      mode = "menu";
      notice = options.why ?? null;
      m.redraw();
      return;
    }
    const manual = relaylessFallback(current) ?? current.methods[0];
    void begin(current, manual, {
      fromChooser: true,
      accountId: reauthAccountId ?? undefined,
      notice: options.why,
      isRelaySkipped: true,
      isFromClick: options.isFromClick,
    });
  }

  function hasOtherWays(current: Lane): boolean {
    return current.methods.length > 1;
  }

  function stepBlock(step: 1 | 2, isLast: boolean, children: m.Children): m.Vnode {
    const base = isLast ? css.STEP_LAST : css.STEP;
    return m("div", { class: `${base} ${activeStep === step ? "" : css.STEP_DIMMED}` }, children);
  }

  function stepLabel(num: string | null, text: string): m.Vnode {
    return m("div", { class: css.STEP_LABEL }, [num !== null ? m("span", { class: css.STEP_NUM }, num) : null, text]);
  }

  function statusScreen(
    kind: "pending" | "success" | "error",
    title: string,
    detail: string | null,
    mark: m.Children = null,
  ): m.Vnode {
    const glyph =
      kind === "pending"
        ? spinnerIcon(24)
        : kind === "success"
          ? icon("check", { size: 20, strokeWidth: 2.5 })
          : warningIcon(20);
    const disc =
      kind === "pending"
        ? css.STATUS_DISC_PENDING
        : kind === "success"
          ? css.STATUS_DISC_SUCCESS
          : css.STATUS_DISC_ERROR;
    return m("div", { class: css.STATUS, "data-e2e": `status-${kind}` }, [
      m("div", { class: disc }, m.trust(glyph)),
      m("h3", { class: css.STATUS_TITLE }, title),
      detail !== null ? m("p", { class: css.STATUS_DETAIL }, detail) : null,
      mark,
    ]);
  }

  function pickLane(candidate: Lane): void {
    begin(candidate, candidate.methods[0], { fromChooser: true, isFromClick: true });
  }

  /** IntroChooserModal's ChooserRow. */
  function laneRow(candidate: Lane): m.Vnode {
    return m(
      "button",
      {
        type: "button",
        key: candidate.id,
        class: css.CHOOSER_ROW,
        // Hooks for the cross-repo Electron e2e (mngr-internal's `test_snapshot_resume.py`).
        // Attributes rather than copy or tailwind classes: it drives this dialog from another
        // repo, so anything it keys on must survive a wording change or a re-port.
        "data-e2e": `lane-${candidate.id}`,
        onclick: () => pickLane(candidate),
      },
      [
        m("span", { class: css.CHOOSER_ROW_MARK }, m.trust(providerMark(candidate.id, 30))),
        m("span", { class: css.CHOOSER_ROW_TEXT }, [
          m("span", { class: css.CHOOSER_ROW_NAME }, candidate.provider_name),
          // A lane with nothing non-obvious to say has no subtitle, and gets no empty line
          // where one would be -- the row simply sits shorter than its neighbours.
          candidate.subtitle === "" ? null : m("span", { class: css.CHOOSER_ROW_BODY }, candidate.subtitle),
        ]),
        m("span", { class: css.CHEVRON }, m.trust(icon("chevron-right", { size: 20 }))),
      ],
    );
  }

  /** Fetch the lanes and the accounts. Also the retry after either fails. */
  async function load(): Promise<void> {
    busy = true;
    loadError = null;
    try {
      await loadLanesAndAccountsWithRetry();
    } catch (e) {
      const lines = plainFailureLines(e, "Couldn't load the list of providers", {
        requestKind: "read",
        retry: "button",
      });
      loadError = { message: plainFailureSentence(lines), details: lines.details, isHelpOwed: lines.isHelpOwed };
    } finally {
      busy = false;
      m.redraw();
    }
  }

  /** The providers, or the accounts, that could not be read: the shared in-page failure state, page-sized when no
   *  provider was listed (nothing is left to choose from), else inline above the providers. An agent needs an
   *  account to run on, so none is offered while nothing is signed in. */
  function renderLoadFailure(failure: ChooserFailure, isInline: boolean): m.Children {
    return m(FailureState, {
      connection: getShellConnection(),
      failure,
      action: { label: busy ? "Loading…" : "Try again", onclick: () => void (busy ? undefined : load()) },
      inline: isInline,
      isAgentWithheld: getAccounts().length === 0,
      extra: isInline ? "provider-load-failed mb-4" : "provider-load-failed py-10",
    });
  }

  function renderChooser(isAddingAnother: boolean): m.Children {
    if (loadError !== null && !areLanesLoaded()) return renderLoadFailure(loadError, false);
    if (!areLanesLoaded()) return statusScreen("pending", "Loading providers...", null);
    if (isAddingAnother) {
      return [
        m("p", { class: css.LEAD }, MULTIPLE_SUBSCRIPTIONS_LINE),
        // Tiles, not rows, so on a laptop's window every lane fits the dialog without a scroll.
        m(
          "div",
          { class: css.LANE_TILE_GRID },
          getLanes().map((candidate) =>
            laneTile(candidate, { "data-e2e": `lane-${candidate.id}`, onclick: () => pickLane(candidate) }),
          ),
        ),
      ];
    }
    // Signed-in accounts lead: what you already have is the answer to "can I chat?", so it
    // must not hide below the fold of a long provider list. Both section headers exist only
    // once there IS a signed-in section -- a first-run user sees the bare provider list,
    // with nothing to explain.
    const signedIn = renderAccounts();
    return [
      signedIn,
      // The providers are listed but the accounts may not be, so the failure sits above them with a way to load again.
      loadError !== null ? renderLoadFailure(loadError, true) : null,
      signedIn !== null ? m("div", { class: `${css.SECTION_LABEL} mt-6` }, "Add more") : null,
      m("div", { class: css.ROW_STACK }, getLanes().map(laneRow)),
      roomRow(),
    ];
  }

  /** "Chat room (no provider)": the last row when the chooser was opened for a chat awaiting its first send, which
   *  then becomes a room among the workspace's people instead of a chat with an agent (section 7.3). Last, under
   *  the providers: the chooser's job is signing in, and a room is the way out of that, not the point of it. */
  function roomRow(): m.Children {
    if (!isRoomChoiceOffered()) return null;
    return m("div", { class: `${css.ROW_STACK} mt-6` }, [
      // The pickable row anchors the pick target's stretched after-box; without it the box would cover the dialog.
      m("div", { class: css.ACCOUNT_ROW_PICKABLE }, [
        m(
          "button",
          {
            type: "button",
            class: css.ACCOUNT_PICK,
            "data-e2e": "pick-room",
            onclick: () => pickRoom(),
          },
          [
            m("span", { class: "flex w-6 shrink-0 items-center justify-center text-content-subtle" }, peopleGlyph(20)),
            m("span", { class: `${css.OPTION_ROW_NAME} min-w-0 flex-1 truncate` }, "Chat room (no provider)"),
          ],
        ),
      ]),
    ]);
  }

  /** A signed-in account is a STATE, not a place to navigate to, so the row reads as a listed
   *  fact with two explicit actions beside it. When the chooser was opened to pick an account,
   *  the row itself also picks it; an account the caller refuses is listed but not
   *  pickable, with the word for why beside it. Re-auth stays reachable because an expired
   *  credential is otherwise a dead end: without it the only way back is to delete the account,
   *  which orphans every chat bound to it rather than reviving them. */
  function renderAccounts(): m.Children {
    const signedIn = getAccounts();
    if (signedIn.length === 0) return null;
    const confirming = signedIn.find((account) => account.id === confirmingDelete) ?? null;
    const picking = isPickingAccount();
    const unpickable = getUnpickableAccount();
    return m("div", [
      m("div", { class: css.SECTION_LABEL }, "Signed in"),
      m(
        "div",
        { class: css.ROW_STACK },
        signedIn.map((account) => {
          const unpickableNote =
            unpickable !== null && account.id === unpickable.accountId ? UNPICKABLE_NOTES[unpickable.reason] : null;
          const identity = [
            m(
              "span",
              { class: "flex w-6 shrink-0 items-center justify-center" },
              m.trust(providerMark(account.lane, 20)),
            ),
            m("span", { class: `${css.OPTION_ROW_NAME} min-w-0 flex-1 truncate` }, account.label),
          ];
          return m("div", { class: picking ? css.ACCOUNT_ROW_PICKABLE : css.ACCOUNT_ROW, key: account.id }, [
            picking
              ? m(
                  "button",
                  {
                    type: "button",
                    class: css.ACCOUNT_PICK,
                    disabled: unpickableNote !== null,
                    "data-e2e": `pick-account-${account.id}`,
                    onclick: () => pickAccount(account.id),
                  },
                  identity,
                )
              : identity,
            picking && unpickableNote !== null
              ? m("span", { class: unpickableNote.class }, unpickableNote.text)
              : null,
            accountActions(account),
          ]);
        }),
      ),
      confirming !== null
        ? removeAccountDialog(
            confirming,
            () => {
              confirmingDelete = null;
              void removeAccount(confirming);
            },
            () => {
              confirmingDelete = null;
            },
          )
        : null,
    ]);
  }

  /** "Sign in again" and remove, for someone who may change accounts. */
  function accountActions(account: ReturnType<typeof getAccounts>[number]): m.Children {
    return [
      m(
        Button,
        {
          variant: "ghost",
          sm: true,
          extra: css.ACCOUNT_ACTION,
          ...hoverTooltipAttrs("Sign in again, keeping this account and every chat on it"),
          onclick: () => void reauthenticate(account.id, account.lane, account.reauth_method, { isFromClick: true }),
        },
        "Sign in again",
      ),
      m(
        Button,
        {
          variant: "ghost",
          sm: true,
          icon: true,
          extra: css.ACCOUNT_ACTION,
          "aria-label": `Remove ${account.label}`,
          ...hoverTooltipAttrs(`Remove ${account.label}`),
          onclick: () => {
            confirmingDelete = account.id;
          },
        },
        m.trust(icon("trash", { size: 16 })),
      ),
    ];
  }

  /** ProviderSignInModal's stepsBlock, step 1, plus the old modal's copy-link fallback. */
  function openLinkStep(url: string, label: string, title = "Open the sign-in page"): m.Vnode {
    return stepBlock(1, false, [
      stepLabel("1", title),
      m(
        "a",
        {
          class: buttonClass("primary", { block: true, iconEnd: true }),
          ...buttonPartAttrs("primary", false),
          href: url,
          target: "_blank",
          rel: "noopener noreferrer",
          onclick: () => {
            activeStep = 2;
          },
        },
        [m("span", label), m.trust(icon("external-link", { size: 16 }))],
      ),
      m("p", { class: css.HINT }, [
        "Didn't open? ",
        m(
          "button",
          { type: "button", class: css.HINT_ACTION, onclick: () => void copyToClipboard(url, "link") },
          copied === "link" ? "Link copied" : copyFailed ? "Failed to copy" : "Copy the link",
        ),
        copied === "link" ? "" : copyFailed ? " -- copy it manually:" : " and paste it into your browser.",
      ]),
      copyFailed ? m("div", { class: css.RAW_VALUE, tabindex: 0 }, url) : null,
    ]);
  }

  /** stepsBlock, step 2. */
  function pasteCodeStep(): m.Vnode {
    return stepBlock(2, true, [
      stepLabel("2", PASTE_STEP_LABEL),
      m("div", { class: css.FIELD_ROW }, [
        m("input", {
          class: inputClass({ mono: true, extra: "flex-1" }),
          ...FIELD_PART,
          type: "text",
          value: codeInput,
          // No placeholder. It read as an instruction about the code's SHAPE, and the shape
          // differs per lane -- Google's is nothing like `CODE#STATE`. The step label already
          // says what to paste, so an example that is wrong half the time is worse than none.
          spellcheck: false,
          autocomplete: "off",
          onfocus: () => {
            activeStep = 2;
          },
          oninput: (event: Event) => {
            codeInput = (event.target as HTMLInputElement).value;
          },
          onkeydown: (event: KeyboardEvent) => {
            if (event.key === "Enter" && codeInput.trim() !== "") {
              event.preventDefault();
              void send(() => submitCode(codeInput.trim()), true);
            }
          },
        }),
        m(
          Button,
          {
            variant: "primary",
            disabled: busy || codeInput.trim() === "",
            onclick: () => void send(() => submitCode(codeInput.trim()), true),
          },
          "Verify code",
        ),
      ]),
      m("p", { class: css.HINT }, "Signed in without a code? This closes by itself."),
    ]);
  }

  /** Ours: the device flow's step 2. The code is ours to show and it goes INTO the
   *  browser, so there is no field -- we poll, and Copy is the whole interaction. */
  function showCodeStep(code: string | null): m.Vnode {
    return stepBlock(2, true, [
      stepLabel("2", "Enter this code on that page"),
      m("div", { class: css.FIELD_ROW }, [
        m("div", { class: css.CODE }, code ?? ""),
        m(
          Button,
          {
            variant: "secondary",
            disabled: code === null,
            onclick: () => void copyToClipboard(code ?? "", "code"),
          },
          copied === "code" ? "Copied" : copyFailed ? "Failed to copy" : "Copy code",
        ),
      ]),
      m("p", { class: css.HINT }, "Waiting for you to finish in the browser..."),
    ]);
  }

  /** Step 2 when the page gives no code: approving it there is the whole step. */
  function approveStep(): m.Vnode {
    return stepBlock(2, true, [
      stepLabel("2", "Approve the sign-in on that page"),
      m("p", { class: css.HINT }, "Waiting for you to finish in the browser..."),
    ]);
  }

  /** The browser sequence for one method. */
  function stepsBody(current: Lane, currentMethod: LaneMethod): m.Children {
    const flow = getFlow();
    if (flow === null) return null;
    const lead =
      flow.shape === "code_then_wait"
        ? `Use your ${current.provider_name} account. Open the page below and enter the code we show you.`
        : flow.shape === "url_then_wait"
          ? `Use your ${current.provider_name} account. Open the page below and approve the sign-in.`
          : `Use your ${current.provider_name} account. Approve access in your browser, and if it gives you a code, paste it below.`;
    return [
      m("p", { class: css.LEAD }, currentMethod.description || lead),
      flow.url !== null ? openLinkStep(flow.url, `Open ${current.provider_name} sign-in page`) : null,
      flow.shape === "code_then_wait"
        ? showCodeStep(flow.code)
        : flow.shape === "url_then_wait"
          ? approveStep()
          : pasteCodeStep(),
    ];
  }

  /** ProviderSignInModal's apiKey case. With one provider it is just the field; with a
   *  list it is the two-step pick-then-paste, which is the interesting one. */
  function apiKeyBody(current: Lane): m.Children {
    const choices = current.key_providers;
    const selected = choices.find((candidate) => candidate.provider_id === keyProvider) ?? null;
    const withPicker = choices.length > 1;
    const canSubmit = (): boolean =>
      !busy && getFlow() !== null && keyInput.trim() !== "" && !(withPicker && keyProvider === null);
    const keyField = m("div", { class: css.FIELD_ROW }, [
      m("input", {
        class: inputClass({ mono: true, extra: "flex-1" }),
        ...FIELD_PART,
        type: "password",
        value: keyInput,
        placeholder: selected?.hint || method?.key_hint || "Paste your key",
        spellcheck: false,
        autocomplete: "off",
        "data-1p-ignore": "",
        "data-e2e": "api-key-input",
        oninput: (event: Event) => {
          keyInput = (event.target as HTMLInputElement).value;
        },
        onkeydown: (event: KeyboardEvent) => {
          if (event.key === "Enter" && canSubmit()) {
            event.preventDefault();
            void send(() => submitKey(keyInput.trim(), keyProvider));
          }
        },
      }),
      m(
        Button,
        {
          variant: "primary",
          disabled: !canSubmit(),
          "data-e2e": "save-key",
          onclick: () => void send(() => submitKey(keyInput.trim(), keyProvider)),
        },
        "Save & finish",
      ),
    ]);

    const savedAs =
      selected !== null && selected.env_var !== ""
        ? m("p", { class: css.HINT }, `Saved as ${selected.env_var} for this agent.`)
        : null;

    if (!withPicker) {
      // A provider you have to subscribe to before a key exists gets that as an explicit first
      // step, rather than a sentence hoping you already did it.
      const signupUrl = method?.signup_url ?? "";
      if (signupUrl === "") {
        return m("div", [
          m("div", { class: css.SECTION_LABEL }, "Use an API key"),
          m("p", { class: css.LEAD }, method?.description ?? `Paste a ${current.provider_name} API key.`),
          stepLabel(null, "Your API key"),
          keyField,
          savedAs,
        ]);
      }
      // Same screen as any other pasted key -- one field and a button -- with the place to GET
      // the key named above it. It was a numbered 1-2 sequence, which read as a two-part
      // procedure when step one is "go to a website if you have not already". The link is the
      // instruction; the form is the whole task.
      return m("div", [
        m("div", { class: css.SECTION_LABEL }, "Use an API key"),
        m("p", { class: css.LEAD }, [
          method?.description ?? `Paste a ${current.provider_name} API key.`,
          " Get one at ",
          m(
            "a",
            { class: css.LEAD_LINK, href: signupUrl, target: "_blank", rel: "noopener noreferrer" },
            signupUrl.replace(/^https?:\/\//, ""),
          ),
          ".",
        ]),
        stepLabel(null, "Your API key"),
        keyField,
        savedAs,
      ]);
    }
    return m("div", [
      m("p", { class: css.LEAD }, method?.description ?? "Pick the provider, then paste its key."),
      stepBlock(1, false, [
        stepLabel("1", "Pick your provider"),
        m(Dropdown<string>, {
          options: current.key_providers.map((candidate) => ({
            value: candidate.provider_id,
            label: candidate.display,
            detail: candidate.env_var === "" ? undefined : candidate.env_var,
          })),
          value: keyProvider,
          placeholder: "Choose a provider...",
          "aria-label": "Provider",
          onSelect: (providerId) => {
            keyProvider = providerId;
            activeStep = 2;
          },
        }),
      ]),
      stepBlock(2, true, [
        stepLabel("2", "Paste your API key"),
        keyField,
        m(
          "p",
          { class: css.HINT },
          selected !== null && selected.env_var !== ""
            ? `Saved as ${selected.env_var} for this agent.`
            : "Pick a provider to see where the key is saved.",
        ),
      ]),
    ]);
  }

  /** The menu: this lane's primary method inline, with its alternates under it. The
   *  the harness's own menu, which is why the section labels read the way they do. */
  function menuBody(current: Lane): m.Children {
    const primary = method ?? current.methods[0];
    const others = offeredMethods(current).filter((candidate) => candidate.id !== primary.id);
    return m("div", { class: "flex flex-col" }, [
      notice !== null ? m("p", { class: css.HINT }, notice) : null,
      m("div", { class: css.SECTION_LABEL }, isPaste(primary) ? "Use an API key" : "Use your subscription"),
      isPaste(primary) ? apiKeyBody(current) : stepsBody(current, primary),
      others.length > 0
        ? m("div", { class: css.SECTION_BREAK }, [
            m("div", { class: css.SECTION_LABEL }, "Other ways to sign in"),
            m(
              "div",
              { class: css.ROW_STACK },
              others.map((candidate) =>
                m(
                  "button",
                  {
                    type: "button",
                    key: candidate.id,
                    class: css.OPTION_ROW,
                    "data-e2e": `method-${candidate.id}`,
                    // Carry the account through. Picking another way in during a RE-AUTH is
                    // still that account's re-auth: dropping the id here would mint a new
                    // account and orphan every chat bound to the old one, on success.
                    onclick: () =>
                      begin(current, candidate, {
                        fromChooser: false,
                        accountId: reauthAccountId ?? undefined,
                        isFromClick: true,
                      }),
                  },
                  [
                    m("span", { class: "flex min-w-0 flex-col" }, [
                      m("span", { class: css.OPTION_ROW_NAME }, candidate.label),
                      m("span", { class: css.OPTION_ROW_DESC }, candidate.description),
                    ]),
                    m("span", { class: css.CHEVRON }, m.trust(icon("chevron-right", { size: 20 }))),
                  ],
                ),
              ),
            ),
          ])
        : null,
    ]);
  }

  /** The desktop app opened the page and relays its callback: all that is left is the browser. */
  function relayBody(current: Lane): m.Children {
    const flow = getFlow();
    return [
      m("p", { class: css.LEAD }, `Finish signing in to ${current.provider_name} in your browser.`),
      method !== null && method.note !== ""
        ? m("div", { class: css.NOTE, "data-e2e": "method-note" }, m.trust(renderMarkdown(method.note)))
        : null,
      m("div", { class: css.RELAY_ACTIONS }, [
        m(
          Button,
          {
            variant: "secondary",
            "data-e2e": "open-sign-in-again",
            onclick: () => {
              if (flow === null || flow.relay_url === null) return;
              void relay(flow.relay_url, flow.flow_id).then((answer) => {
                if (answer === null) return;
                // Try again reuses the flow's port, so a taken one is not drawn afresh here.
                if (answer === "port_taken") isRelayUnavailable = true;
                // The user may have gone back, closed the chooser, or finished meanwhile.
                const live = getFlow();
                const isStillWaiting =
                  mode === "relay" &&
                  live !== null &&
                  live.flow_id === flow.flow_id &&
                  live.status.state === "pending";
                if (answer !== "relaying" && isStillWaiting)
                  signInAnotherWay(current, {
                    why: "Imbue Studio couldn't open the sign-in page. Sign in here instead:",
                  });
              });
            },
          },
          "Try again",
        ),
        hasOtherWays(current)
          ? m(
              Button,
              {
                variant: "secondary",
                "data-e2e": "sign-in-another-way",
                onclick: () => signInAnotherWay(current, { isFromClick: true }),
              },
              "Try another way",
            )
          : null,
      ]),
    ];
  }

  /** Sign in to this account again, into the folder it already has, the way it signed in before. */
  async function reauthenticate(
    accountId: string,
    laneId: string,
    methodId: string,
    tab: { isFromClick?: boolean; signInTab?: PendingTab | null },
  ): Promise<void> {
    const owner = getLanes().find((candidate) => candidate.id === laneId);
    if (owner === undefined) {
      tab.signInTab?.close();
      return;
    }
    const reauthMethod = owner.methods.find((candidate) => candidate.id === methodId) ?? owner.methods[0];
    await begin(owner, reauthMethod, { fromChooser: true, accountId, ...tab });
  }

  return {
    async oninit() {
      await load();
      // Opened ON an account rather than to add one: a dead-account notice, or a provider
      // card whose credential expired. Land on that account's sign-in, not the lane list.
      const accountId = takeChooserAccountId();
      const laneId = takeChooserLaneId();
      // The lanes have loaded since the click that opened the chooser, which a browser no longer counts: the tab
      // for the sign-in's page is the one that click opened, if it opened one.
      const signInTab = takeChooserSignInTab();
      if (accountId !== null) {
        const account = getAccounts().find((candidate) => candidate.id === accountId);
        if (account === undefined) signInTab?.close();
        else await reauthenticate(account.id, account.lane, account.reauth_method, { signInTab });
        return;
      }
      const requested = laneId === null ? undefined : getLanes().find((candidate) => candidate.id === laneId);
      if (requested === undefined) signInTab?.close();
      else await begin(requested, requested.methods[0], { fromChooser: true, signInTab });
    },

    onremove() {
      // A modal closed mid-flow must not leave a CLI waiting on a browser tab that is gone.
      abortFlow();
      // A sign-in still starting has no flow to end yet. With no lane it stands down when it lands: it ends that
      // sign-in and closes the tab it opened.
      lane = null;
    },

    view(vnode) {
      const onClose = (): void => {
        abortFlow();
        reset();
        vnode.attrs.onDismiss();
      };
      const flow = getFlow();
      const current = lane;
      const isSuccess = flow !== null && flow.status.state === "ok";
      // `busy` excludes the PREVIOUS attempt's failure. `begin` clears `error` and sets
      // `busy`, but the flow object is only replaced once the POST returns -- and spawning a
      // PTY takes seconds -- so without this, "Try again" re-renders the identical error
      // screen it was clicked on and reads as a dead button. Each extra click starts another
      // sign-in, and each one kills the previous CLI.
      const isFailed = !busy && flow !== null && flow.status.state === "failed";
      // Spawning the CLI and scraping its first screen takes seconds, and so does checking
      // a submitted credential -- long enough that an empty panel reads as a missed click.
      // A resolved flow wins: `isSuccess` / `isFailed` are tested before this, so holding
      // for the verdict cannot outlive the verdict.
      const isPending = current !== null && (busy || awaitingVerdict);
      const isAddingAnother = vnode.attrs.isFirstRun === true && getAccounts().length > 0;

      const title = isSuccess
        ? "Signed in"
        : current === null
          ? isAddingAnother
            ? ADD_ANOTHER_AI_TITLE
            : "Pick your AI provider"
          : mode === "apiKey" && current.key_providers.length > 1
            ? "Sign in with API key"
            : `Sign in to ${current.provider_name}`;

      let body: m.Children;
      // The screen's buttons, pinned under the body so a body that scrolls (an opened See details) cannot carry them
      // out of sight.
      let footer: m.Children = null;
      if (current === null) {
        body = renderChooser(isAddingAnother);
      } else if (isSuccess) {
        body = statusScreen(
          "success",
          "All set",
          [
            reauthAccountId === null
              ? `Signed in. ${current.provider_name} is ready to use.`
              : "Signed in again. Every chat on this provider can take a turn once more.",
            flow.status.detail === null ? "" : ` ${flow.status.detail}.`,
          ].join(""),
          m("div", { class: css.STATUS_MARK }, [m.trust(providerMark(current.id, 18)), current.provider_name]),
        );
      } else if (isFailed || error !== null) {
        const failure: ChooserFailure | null =
          isFailed && flow.status.detail !== null
            ? { message: flow.status.detail, details: flow.status.details ?? null, isHelpOwed: false }
            : error;
        body = statusScreen(
          "error",
          "That didn't work",
          failure?.message ?? null,
          m(SeeDetails, { details: failure?.details ?? null }),
        );
        // Try again first and primary, then the other ways out, secondary.
        footer = [
          m(
            Button,
            {
              variant: "primary",
              disabled: busy,
              onclick: () =>
                void begin(current, method ?? current.methods[0], {
                  fromChooser: cameFromChooser,
                  accountId: reauthAccountId ?? undefined,
                  isFromClick: true,
                }),
            },
            "Try again",
          ),
          hasOtherWays(current)
            ? m(
                Button,
                {
                  variant: "secondary",
                  disabled: busy,
                  "data-e2e": "sign-in-another-way",
                  onclick: () => signInAnotherWay(current, { isFromClick: true }),
                },
                "Try another way",
              )
            : null,
          failureRemedies(failure),
        ];
      } else if (isPending) {
        body = statusScreen(
          "pending",
          "Signing in...",
          awaitingVerdict
            ? "Checking your code with the provider."
            : isOpeningBrowser
              ? "Opening your browser."
              : "Preparing your sign-in.",
        );
      } else if (mode === "relay") {
        body = relayBody(current);
      } else if (mode === "apiKey") {
        body = apiKeyBody(current);
      } else if (mode === "menu") {
        body = menuBody(current);
      } else {
        body = method === null ? null : stepsBody(current, method);
      }

      // Which height this screen gets -- the width is one value for all of them.
      // A verdict is a sentence and gets the shallow ceiling; the lane list is the tallest
      // thing the flow shows. The body then sizes to its content within that, so a two-line
      // confirmation is a two-line panel rather than the tallest screen's height filled out
      // with white space.
      //
      // A PENDING verdict deliberately keeps the height of the screen it interrupts. Checking a
      // credential can take well under a second, and collapsing to the short status panel and
      // straight back up reads as a flinch. A settled verdict -- signed in, or failed -- is a
      // screen the user will sit on, so that one takes the height it deserves.
      const settledScreen: css.PanelScreen =
        current === null ? (isAddingAnother ? "laneTiles" : "chooser") : mode === "menu" ? "menu" : "form";
      const screen: css.PanelScreen = isPending
        ? settledScreen
        : isSuccess || error !== null || (current === null && loadError !== null && !areLanesLoaded())
          ? "status"
          : settledScreen;
      // The lane rows keep a floor: the flow always returns there, and a panel that shrinks
      // under the pointer on the way back reads as something having gone wrong. Add another
      // AI's tiles have none, which would only pad them with white space.
      const bodyClass = css.panelBody(screen);

      return m(
        "div",
        // The standard modal scrim, stacked at --layer-overlay like every other dialog.
        // Dismissal keys off mouse DOWN, via the shared helper, because a click fires
        // wherever the press ENDED: selecting the device code or the several-hundred
        // character sign-in URL and releasing past the dialog's edge would otherwise read
        // as "close this" and abort the flow the code was being copied out of.
        {
          class:
            vnode.attrs.isFirstRun === true ? `${MODAL_OVERLAY_CLASS} ${css.FIRST_RUN_DIALOG}` : MODAL_OVERLAY_CLASS,
          ...backdropDismissAttrs(onClose),
        },
        [
          m(
            "div",
            {
              class: css.MODAL,
              role: "dialog",
              "aria-modal": "true",
              "aria-label": "Pick your AI provider",
              "data-e2e": "provider-chooser",
              ...partAttrs("dialog"),
            },
            m("div", { class: css.PANEL }, [
              m("div", { class: css.HEADER, ...partAttrs("dialog-header") }, [
                current !== null
                  ? m(
                      Button,
                      { variant: "ghost", sm: true, icon: true, onclick: back, "aria-label": "Back", extra: "-ml-2" },
                      m.trust(icon("chevron-left", { size: 16 })),
                    )
                  : null,
                m("h2", { class: css.TITLE, ...partAttrs("dialog-title") }, title),
                // Which harness this connection will run on. Not a picker: provider ->
                // harness is fixed in V1, so there is nothing to choose -- but it is still the
                // fact you want before you hand over a credential, so the header states it.
                m("span", { class: css.HEADER_END }, [
                  current !== null && !isSuccess && !isPending
                    ? m("span", { class: css.RUNS_ON }, [
                        m("span", { class: css.RUNS_ON_PREFIX }, "Runs on"),
                        m("span", { class: css.RUNS_ON_NAME }, current.harness_label),
                      ])
                    : null,
                  m(
                    Button,
                    {
                      variant: "ghost",
                      sm: true,
                      icon: true,
                      onclick: onClose,
                      "aria-label": "Close",
                      extra: "-mr-1",
                    },
                    m.trust(icon("close", { size: 16 })),
                  ),
                ]),
              ]),
              m(
                "div",
                {
                  class: bodyClass,
                  oncreate: (node: m.VnodeDOM) => {
                    if (current === null) (node.dom as HTMLElement).scrollTop = savedScroll;
                  },
                  onscroll: (event: Event) => {
                    if (current === null) savedScroll = (event.target as HTMLElement).scrollTop;
                  },
                },
                body,
              ),
              isSuccess
                ? m(
                    "div",
                    { class: css.FOOTER },
                    m(
                      "div",
                      { class: css.FOOTER_ROW },
                      m(Button, { variant: "primary", "data-e2e": "done", onclick: onClose }, "Done"),
                    ),
                  )
                : footer !== null
                  ? m("div", { class: css.FOOTER }, m("div", { class: css.FOOTER_ROW }, footer))
                  : null,
            ]),
          ),
        ],
      );
    },
  };
}

/** A failure on one of the chooser's screens: the sentence, what goes behind "See details", and whether it owes the
 *  person help. */
interface ChooserFailure {
  readonly message: string;
  readonly details: string | null;
  readonly isHelpOwed: boolean;
}

const SIGN_IN_FAILED_WITH_NO_REASON = "The sign-in didn't complete.";

/** A refused or unanswered sign-in request: the server's own sentence where it wrote one, else ours. */
function signInFailure(e: unknown): ChooserFailure {
  const failure = describeRequestFailure(e);
  const told = failureSentence(failure, "The sign-in didn't complete", { retry: "button" });
  if (failure.cause !== "user_facing" && told.isHelpOwed) {
    return { message: SIGN_IN_FAILED_WITH_NO_REASON, details: told.details, isHelpOwed: true };
  }
  return told;
}

/** What a sign-in that failed offers when it owes help: "Ask an agent to fix this", or "Report a bug" while nothing
 *  is signed in, since an agent needs an account to run on. */
function failureRemedies(failure: ChooserFailure | null): m.Children {
  return failure === null
    ? null
    : m(FailureRemedies, {
        connection: getShellConnection(),
        failure,
        variant: "secondary",
        isAgentWithheld: getAccounts().length === 0,
      });
}
