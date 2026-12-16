/**
 * Provider accounts and the sign-in flows that create them.
 *
 * A "lane" is an AI provider reached through a particular harness -- what the UI calls a
 * provider. Several lanes can share a harness (Opencode Go and a raw API key both run on
 * Pi), so the chooser lists lanes, not harnesses.
 *
 * A sign-in takes one of these shapes and the server tells us which, per method, so nothing
 * here has to know what a harness is:
 *
 *   url_then_code   here is a link; approve in the browser and paste the code back
 *   code_then_wait  here is a link and a one-time code; type it there and we wait
 *   url_then_wait   here is a link; approve there and we wait
 *   paste           paste a key; no terminal involved
 *   browser         here is a link; finish in the browser and it completes by itself
 *
 * A browser sign-in whose page the server offers as `relay_url` can be handed to the minds
 * desktop app, which opens it and relays its callback (see `providerRelay.ts`).
 *
 * Flows are single-flight on the server -- it holds one live sign-in at a time -- so this
 * keeps one flow's state and starting another abandons the first.
 */

import m from "mithril";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import { FIRST_RUN_EXIT_COVER_MS } from "@imbue/workspace-ui/src/embed";
import { ReconnectBackoff } from "@imbue/workspace-ui/src/models/backoff";
import { type PendingTab, endProviderRelay } from "./providerRelay";

export type FlowShape = "url_then_code" | "code_then_wait" | "url_then_wait" | "paste" | "browser";
export type FlowState = "pending" | "ok" | "failed";

export interface LaneMethod {
  id: string;
  label: string;
  description: string;
  /** Empty unless the provider has to be signed up for before a key exists. */
  signup_url: string;
  /** What a key looks like, for a paste method's field on a lane without key providers; empty otherwise. */
  key_hint: string;
  /** Markdown shown while the sign-in waits on the browser; empty when it needs no account setting. */
  note: string;
  shape: FlowShape;
  is_primary: boolean;
}

export interface KeyProvider {
  provider_id: string;
  display: string;
  env_var: string;
  hint: string;
}

export interface Lane {
  id: string;
  provider_name: string;
  subtitle: string;
  harness: string;
  /** The harness's display name ("Claude Code"), for the header's "Runs on" line. */
  harness_label: string;
  methods: LaneMethod[];
  key_providers: KeyProvider[];
}

export interface ProviderAccount {
  id: string;
  lane: string;
  /** Which harness runs this account -- what the combo card greys a row by. */
  harness: string;
  /** The provider noun on its own ("Groq"), and the harness's display name ("Pi"). The card
   *  renders them at different sizes on one row; `label` is the same thing composed. */
  provider: string;
  harness_label: string;
  seq: number;
  /** The name the user gave this account, or "" for the provider's own. `provider` already
   *  reflects it -- this is here so the rename field can tell "never renamed" from "renamed
   *  to what it was called anyway". */
  name: string;
  /** Already composed server-side ("Anthropic 2 (Claude Code)") -- see accounts_endpoints. */
  label: string;
  /** The lane method "Sign in again" runs: a key account is given a key again, not a browser sign-in. */
  reauth_method: string;
  /** When the account last finished a sign-in (ISO 8601), or null for one signed in before this was kept. */
  signed_in_at: string | null;
}

interface FlowStart {
  flow_id: string;
  shape: FlowShape;
  url: string | null;
  code: string | null;
  /** The page the desktop app can open for this sign-in and relay the callback of. */
  relay_url: string | null;
}

interface FlowStatus {
  state: FlowState;
  detail: string | null;
  /** What goes behind "See details" under a failed flow's ``detail``. */
  details?: string | null;
  account_id: string | null;
}

let lanes: Lane[] = [];
let accounts: ProviderAccount[] = [];
let mru: string | null = null;
// The account the user pinned as the one a new chat launches on, or null when nothing is
// pinned and the most recently used one stands in.
let defaultAccountId: string | null = null;
let lanesLoaded = false;
// Whether the account list has been fetched once, so an empty list can be told from one not read yet.
let accountsLoaded = false;
let markAccountsLoaded: () => void = () => {};
const firstAccountsLoad = new Promise<void>((resolve) => {
  markAccountsLoaded = resolve;
});

export function getLanes(): Lane[] {
  return lanes;
}

export function getAccounts(): ProviderAccount[] {
  return accounts;
}

/** The account a chat is running on, from its own `account` label.
 *
 * Null when the chat predates accounts, or when the account has since been deleted -- the
 * label is a dangling id in that case, which is the accepted cost of delete-and-re-add.
 */
export function accountForAgent(accountId: string | undefined): ProviderAccount | null {
  if (!accountId) return null;
  return accounts.find((candidate) => candidate.id === accountId) ?? null;
}

/** Whether a chat's `account` label names an account that is no longer signed in (it was signed out).
 *
 * False for a chat from before accounts (no label) and until the account list has loaded, when
 * no account reads as signed in, which says nothing about whether this one is gone.
 */
export function isAccountSignedOut(accountId: string | null | undefined): boolean {
  return !!accountId && areAccountsLoaded() && accountForAgent(accountId) === null;
}

export function getMruAccountId(): string | null {
  return mru;
}

export function getDefaultAccountId(): string | null {
  return defaultAccountId;
}

/** Pin `accountId` as the account a new chat launches on, or unpin it. */
export async function setDefaultAccount(accountId: string, isDefault: boolean): Promise<void> {
  await m.request({ method: "PATCH", url: apiUrl(`/api/accounts/${accountId}`), body: { is_default: isDefault } });
  await loadAccounts();
}

export function areAccountsLoaded(): boolean {
  return accountsLoaded;
}

/** Settles once the account list can choose a new chat's account: after its first read, and after a fresh read, since a
 *  sign-in or a sign-out made on another page (the chat list, another chat) does not reach this page's copy, and a
 *  launch on an account the workspace no longer has is refused. */
export async function whenAccountsReadyToChoose(): Promise<void> {
  await firstAccountsLoad;
  try {
    await loadAccounts();
  } catch (error) {
    console.warn("Could not read the account list again; choosing from the one read before", error);
  }
}

export function areLanesLoaded(): boolean {
  return lanesLoaded;
}

export async function loadLanes(): Promise<void> {
  if (lanesLoaded) return;
  const body = await m.request<{ lanes: Lane[] }>({ method: "GET", url: apiUrl("/api/lanes") });
  lanes = body.lanes;
  lanesLoaded = true;
}

// Whether the first run's provider page (views/FirstRunProvidersPage.ts) is still owed to the workspace's owner.
let firstRunProviderStepPending = false;
// Whether the step ended while this page watched and the shell still keeps the provider page up, for the chrome's
// color to cover the window first.
let isFirstRunProviderPageComingDown = false;
// Whether this page has heard the step end. A workspace never owes it again (`first_run.py`), so a read saying it is
// owed after that is one sent before the end that came back after it.
let hasFirstRunProviderStepEnded = false;

export function isFirstRunProviderStepPending(): boolean {
  return firstRunProviderStepPending;
}

/** Whether the first run's provider page still covers this page: the step is owed, or it ended while this page
 *  watched and the shell has yet to take the page down. A page loaded after the step ended was never under it. */
export function isFirstRunProviderPageUp(): boolean {
  return firstRunProviderStepPending || isFirstRunProviderPageComingDown;
}

// Set by the provider page's frame while the chrome above it washes the page's exit. The shell repeats what the
// chrome can do to that frame alone, so this app's other frames in the window read it here.
const FIRST_RUN_EXIT_WASHED_KEY = "first-run-exit-washed";

/** The chrome said whether it washes the provider page's exit (``washesFirstRunExit``), as that page's frame hears. */
export function noteFirstRunExitWashed(isWashed: boolean): void {
  if (isWashed) sessionStorage.setItem(FIRST_RUN_EXIT_WASHED_KEY, "1");
  else sessionStorage.removeItem(FIRST_RUN_EXIT_WASHED_KEY);
}

/** Take the step as this page just heard it, from a read of the accounts or from the frame the owner left it in. When
 *  it ends under a chrome that washes the exit, the shell keeps the provider page up for the chrome's cover time, and
 *  this page counts it up for as long. */
function noteFirstRunProviderStep(isPending: boolean): void {
  if (isPending && hasFirstRunProviderStepEnded) return;
  const hasJustEnded = firstRunProviderStepPending && !isPending;
  firstRunProviderStepPending = isPending;
  if (hasJustEnded) hasFirstRunProviderStepEnded = true;
  if (!hasJustEnded || sessionStorage.getItem(FIRST_RUN_EXIT_WASHED_KEY) === null) return;
  isFirstRunProviderPageComingDown = true;
  setTimeout(() => {
    isFirstRunProviderPageComingDown = false;
    m.redraw();
  }, FIRST_RUN_EXIT_COVER_MS);
}

// Written by the provider page's frame when the owner leaves it, as it tells the shell. The app's other frames hear
// it as a storage event: the chat window hands its shown chat the keyboard the page held, and a chat page takes
// the step as ended.
const FIRST_RUN_PROVIDER_STEP_DONE_KEY = "first-run-provider-step-done";

/** The route for one moment of the first run's provider page, naming the client the page is framed in when the
 *  shell said which. */
function firstRunProviderStepUrl(moment: "shown" | "done", clientId: string): string {
  const url = apiUrl(`/api/first-run/provider-step/${moment}`);
  return clientId === "" ? url : `${url}?client_id=${encodeURIComponent(clientId)}`;
}

/** The first run's provider page is on the owner's screen, in client ``clientId`` ("" when unknown): the backend
 *  has the shell note it. Nothing waits on the note. */
export async function noteFirstRunProviderStepShown(clientId: string): Promise<void> {
  await m.request({ method: "POST", url: firstRunProviderStepUrl("shown", clientId) });
}

/** The owner left the first run's provider page (Skip or Next), in client ``clientId`` ("" when unknown): it is
 *  never shown again. */
export async function finishFirstRunProviderStep(clientId: string): Promise<void> {
  await m.request({ method: "POST", url: firstRunProviderStepUrl("done", clientId) });
  firstRunProviderStepPending = false;
  hasFirstRunProviderStepEnded = true;
  try {
    localStorage.setItem(FIRST_RUN_PROVIDER_STEP_DONE_KEY, String(Date.now()));
  } catch (error) {
    // The step is done either way: the chat window's shown chat misses the keyboard, and a chat page hears of it
    // at its next read of the accounts.
    console.warn("Could not tell the chat window the first run's provider page was left", error);
  }
}

/** Run ``onDone`` each time another frame of this app reports the first run's provider page left. */
export function onFirstRunProviderStepDoneElsewhere(onDone: () => void): void {
  window.addEventListener("storage", (event: StorageEvent) => {
    if (event.key === FIRST_RUN_PROVIDER_STEP_DONE_KEY && event.newValue !== null) onDone();
  });
}

/** Take the step as ended when another frame reports the provider page left, as the shell does in taking it down,
 *  rather than when this page's own next read of the accounts, which can come back well after, says so. For a page
 *  that waits on the provider page (``isFirstRunProviderPageUp``) to call once, as it starts. */
export function followFirstRunProviderStepElsewhere(): void {
  onFirstRunProviderStepDoneElsewhere(() => {
    noteFirstRunProviderStep(false);
    hasFirstRunProviderStepEnded = true;
    m.redraw();
  });
}

export async function loadAccounts(): Promise<void> {
  const body = await m.request<{
    accounts: ProviderAccount[];
    mru: string | null;
    default: string | null;
    is_first_run_provider_step_pending?: boolean;
  }>({
    method: "GET",
    url: apiUrl("/api/accounts"),
  });
  const hadNoAccount = accountsLoaded && accounts.length === 0;
  accounts = body.accounts;
  mru = body.mru;
  defaultAccountId = body.default;
  noteFirstRunProviderStep(body.is_first_run_provider_step_pending === true);
  accountsLoaded = true;
  markAccountsLoaded();
  if (hadNoAccount) takeAccountSignedInElsewhere();
}

/** A chooser waiting on a first account ends on one signed in outside it (the first run's provider page, another chat,
 *  another device), as its own sign-in would: listed beside "Sign in again", it read as asking for a sign-in still. A
 *  sign-in under way or finished in the chooser itself is left to settle on its own account. */
function takeAccountSignedInElsewhere(): void {
  if (!chooserOpen || chooserOnSignedIn === null) return;
  if (flow !== null && flow.status.state !== "failed") return;
  const landed = getSelectedAccount();
  if (landed !== null) pickAccount(landed.id);
}

/** Run `load` until it succeeds, waiting out a backoff delay after each failure. With
 *  `maxAttempts` it gives up after that many tries and rejects with the last failure; without
 *  it, it never rejects. */
async function retryWithBackoff(load: () => Promise<void>, maxAttempts?: number): Promise<void> {
  const backoff = new ReconnectBackoff();
  for (let attempt = 1; ; attempt += 1) {
    try {
      await load();
      return;
    } catch (error) {
      if (maxAttempts !== undefined && attempt >= maxAttempts) throw error;
      await new Promise((resolve) => setTimeout(resolve, backoff.nextDelay()));
    }
  }
}

/** Load the account list, retrying a failed fetch with backoff until it succeeds.
 *
 * The boot-time caller races the backend coming up: the page can be served before the API
 * answers, and a decision made off one silently failed fetch (whether the composer asks for a
 * provider) would be wrong for the whole page load. Never rejects.
 */
export function loadAccountsWithRetry(): Promise<void> {
  return retryWithBackoff(loadAccounts);
}

/** Enough attempts to outlast the desktop app remaking its connection to the workspace, so that
 *  only a failure that persists reaches the user. */
const LANES_AND_ACCOUNTS_ATTEMPTS = 5;

/** Load the lanes and the accounts the chooser lists, retrying a failure with backoff.
 *
 * The chooser opens the moment a fresh workspace's welcome chat finds no account, which is also
 * when the desktop app's connection to the workspace is youngest. Rejects with the last failure
 * once the attempts run out.
 */
export function loadLanesAndAccountsWithRetry(): Promise<void> {
  return retryWithBackoff(async () => {
    await loadLanes();
    await loadAccounts();
  }, LANES_AND_ACCOUNTS_ATTEMPTS);
}

let isLanesLoadRequested = false;

/** Kick off the lanes' load ahead of the chooser's own, for a page that must know a lane before its chooser
 *  opens. Idempotent, and asked once per page: the chooser's own load covers one that gave up. */
export function requestLanes(): void {
  if (lanesLoaded || isLanesLoadRequested) return;
  isLanesLoadRequested = true;
  retryWithBackoff(loadLanes, LANES_AND_ACCOUNTS_ATTEMPTS).catch((error: unknown) => {
    console.warn("Could not load the providers ahead of a sign-in", error);
  });
}

/** Name an account, or pass "" to go back to the provider's own name.
 *
 * Display only: nothing keys off the name, so this cannot strand a chat. */
export async function renameAccount(accountId: string, name: string): Promise<void> {
  await m.request({ method: "PATCH", url: apiUrl(`/api/accounts/${accountId}`), body: { name } });
  await loadAccounts();
}

export async function deleteAccount(accountId: string): Promise<void> {
  await m.request({ method: "DELETE", url: apiUrl(`/api/accounts/${accountId}`) });
  await loadAccounts();
}

/**
 * The live sign-in, if any. One at a time, matching the server.
 */
let flow: (FlowStart & { status: FlowStatus }) | null = null;
let pollTimer: number | null = null;

export function getFlow(): (FlowStart & { status: FlowStatus }) | null {
  return flow;
}

/** Bumped by every `startFlow`, so a response that has been superseded can tell. */
let startGeneration = 0;

/** Whether this page abandons its live flow as it goes away. */
let isAbortedOnPageHide = false;

/**
 * Start a sign-in. Pass `accountId` to re-authenticate INTO an existing folder, which is
 * what lets every chat already bound to it recover rather than being orphaned. Whether the
 * flow it started is the live one: false when a newer start overtook it.
 */
export async function startFlow(laneId: string, methodId: string, accountId?: string): Promise<boolean> {
  // Which start this is. The server is single-flight and displaces the older flow, so if two
  // POSTs resolve out of order the LATER response is the live one -- and without this the
  // earlier one lands last and leaves `flow` naming a session the server has already forgotten.
  // Every poll then 404s and the modal says the sign-in was replaced, while a live flow exists.
  startGeneration += 1;
  const attempt = startGeneration;
  // A page that goes away mid-sign-in takes the flow with it: nothing would poll or finish it, and its CLI would wait
  // out the server's deadline.
  if (!isAbortedOnPageHide) {
    window.addEventListener("pagehide", abortFlow);
    isAbortedOnPageHide = true;
  }
  // Clear stale sign-in state on client before server replaces it.
  releaseFlow();
  m.redraw();
  const started = await m.request<FlowStart>({
    method: "POST",
    url: apiUrl("/api/accounts"),
    body: { lane_id: laneId, method_id: methodId, account_id: accountId ?? null },
  });
  if (attempt !== startGeneration) return false;
  flow = { ...started, status: { state: "pending", detail: null, account_id: null } };
  // Stopped HERE rather than before the await: two overlapping sign-ins both reached the await
  // with nothing yet to stop, and both then started a poller. The first interval was left with
  // no reference to it, GETting a flow id the server had already forgotten every two seconds
  // for the life of the page.
  stopPolling();
  // A paste flow is waiting on the user, not on a terminal, so there is nothing to poll.
  if (started.shape !== "paste") startPolling();
  m.redraw();
  return true;
}

export async function submitCode(code: string): Promise<void> {
  if (flow === null) return;
  await advance({ code });
}

export async function submitKey(apiKey: string, keyProvider: string | null): Promise<void> {
  if (flow === null) return;
  await advance({ api_key: apiKey, key_provider: keyProvider });
}

async function advance(body: Record<string, unknown>): Promise<void> {
  if (flow === null) return;
  const flowId = flow.flow_id;
  const status = await m.request<FlowStatus>({
    method: "POST",
    url: apiUrl(`/api/accounts/flow/${flowId}`),
    body,
  });
  await settle(status, flowId);
}

async function settle(status: FlowStatus, flowId: string): Promise<void> {
  // A response that outlived its flow must not be applied to the next one: starting a second
  // sign-in displaces the first, and an in-flight poll or submit from the first would
  // otherwise stamp its state -- including "failed" -- onto a flow that is doing fine.
  if (flow === null || flow.flow_id !== flowId) return;
  // A flow that has already settled stays settled. `ok` and `failed` are terminal, and the
  // poller is stopped on reaching one -- but a poll already in flight when that happened still
  // resolves afterwards, and a `pending` from it would put a finished sign-in back on the
  // spinner with nothing left running to correct it.
  if (flow.status.state === "ok" || flow.status.state === "failed") return;
  flow = { ...flow, status };
  if (status.state === "ok") {
    releaseRelay(flow);
    stopPolling();
    // The account the user just created is the one their next chat should use. Without
    // this, someone who picked an account earlier and then added a provider gets the old
    // one, silently.
    if (status.account_id !== null) selectedAccountId = status.account_id;
    await loadAccounts();
    // After `loadAccounts`, so a callback that opens a chat sees the account it will bind to.
    if (status.account_id !== null && chooserOnSignedIn !== null) {
      const run = chooserOnSignedIn;
      chooserOnSignedIn = null;
      chooserOnDismissed = null;
      run(status.account_id);
    }
    // Nothing left to say, so the chooser goes by itself; a success with a detail stays up to show it.
    if (status.detail === null) closeProviderChooser();
  } else if (status.state === "failed") {
    releaseRelay(flow);
    stopPolling();
  }
  m.redraw();
}

function startPolling(): void {
  pollTimer = window.setInterval(() => {
    if (flow === null) {
      stopPolling();
      return;
    }
    const flowId = flow.flow_id;
    m.request<FlowStatus>({ method: "GET", url: apiUrl(`/api/accounts/flow/${flowId}`) })
      .then((status) => settle(status, flowId))
      .catch((error: { code?: number }) => {
        // 404 means the server no longer has this flow -- another sign-in displaced it, or
        // it was torn down. No later tick will say anything different, so swallowing it
        // leaves this screen spinning forever.
        if (error.code === 404 && flow !== null && flow.flow_id === flowId) {
          void settle(
            { state: "failed", detail: "That sign-in stopped before it finished. Start it again.", account_id: null },
            flowId,
          );
          return;
        }
        // Anything else is this poll failing, not the flow. Let the next tick decide.
      });
  }, 2000);
}

function stopPolling(): void {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
}

/** Abandon the live flow. The server terminates the CLI and removes the folder. A keepalive request, so it still
 *  leaves a page that is going away. */
export function abortFlow(): void {
  stopPolling();
  if (flow !== null) {
    const id = flow.flow_id;
    releaseFlow();
    fetch(apiUrl(`/api/accounts/flow/${id}`), { method: "DELETE", keepalive: true }).catch(() => undefined);
  }
}

export function clearFlow(): void {
  stopPolling();
  releaseFlow();
}

/** Forget the live flow, telling the desktop app to stop relaying it if it might be. */
function releaseFlow(): void {
  if (flow !== null) releaseRelay(flow);
  flow = null;
}

function releaseRelay(ended: FlowStart): void {
  if (ended.relay_url !== null) endProviderRelay(ended.flow_id);
}

/**
 * Which account the next chat launches on.
 *
 * The account the user pinned as the default wins; otherwise the one just signed in to;
 * otherwise the most recently used, which the server bumps on every launch -- so "start
 * another one like the last" needs no click. Null means there is nothing to launch on yet: the
 * chat then asks for a provider before anything is typed. The server's
 * `resolve_binding` follows the same order, so a launch the page decides and one it leaves to
 * the server land on the same account.
 */
let selectedAccountId: string | null = null;

/** The account a chat with no agent yet starts on: the one it was minted for, else the selected
 *  one. Null when neither exists: the composer then offers the provider chooser in its place. */
export function accountForFirstSend(accountId: string | undefined): ProviderAccount | null {
  return accountForAgent(accountId) ?? getSelectedAccount();
}

export function getSelectedAccount(): ProviderAccount | null {
  const pinned = accounts.find((account) => account.id === defaultAccountId);
  if (pinned !== undefined) return pinned;
  const chosen = accounts.find((account) => account.id === selectedAccountId);
  if (chosen !== undefined) return chosen;
  const recent = accounts.find((account) => account.id === mru);
  return recent ?? accounts[0] ?? null;
}

/**
 * Whether the chooser is showing. One app-level modal, like the login modal it replaces:
 * accounts are workspace-global, so there is nothing per-chat about picking one.
 */
let chooserOpen = false;
// Which account the chooser should open ON, when it is being opened to fix a specific one
// rather than to add a provider. Module state rather than an attribute because every caller
// reaches the modal through `openProviderChooser`, and threading an argument through a
// 780-line component for two callers is the worse trade.
let chooserAccountId: string | null = null;
// Which lane the chooser should open ON, for a caller that already showed the lanes itself.
let chooserLaneId: string | null = null;
// The tab the opening click opened for the page of the sign-in the chooser opens on.
let chooserSignInTab: PendingTab | null = null;
// What to do once a sign-in succeeds or a signed-in account is picked: launch a chat waiting for
// an account, move a running one, or (unset) nothing. The caller knows which it is; nothing here
// can tell.
let chooserOnSignedIn: ((accountId: string) => void) | null = null;
// What to do if the chooser closes with the sign-in hook still armed: the caller that was
// waiting on a sign-in or a pick (a seeded chat's first send) puts its message back.
let chooserOnDismissed: (() => void) | null = null;
let chooserUnpickable: UnpickableAccount | null = null;
let chooserOnRoomChosen: (() => void) | null = null;

export function isProviderChooserOpen(): boolean {
  return chooserOpen;
}

/** Why the chooser lists a signed-in account it will not pick: the caller is leaving it because
 *  it failed or its plan's usage ran out, or it is the one the chat already runs on. The word
 *  beside the row and whether it reads as an error both follow from it. */
export type UnpickableReason = "failing" | "limited" | "current";

/** A signed-in account the chooser lists but will not pick, and why. */
export interface UnpickableAccount {
  accountId: string;
  reason: UnpickableReason;
}

export interface ProviderChooserIntent {
  /** Re-authenticate THIS account rather than add a provider. */
  accountId?: string;
  /** Open on THIS lane's sign-in rather than the lane list: the caller listed the lanes itself. */
  laneId?: string;
  /** The tab the opening click opened for the page of the sign-in the chooser opens on (`accountId` or `laneId`),
   *  under a chrome that opens no page for it. The chooser shows the page there, or closes the tab. */
  signInTab?: PendingTab | null;
  /** Run once a sign-in succeeds, with the account it produced. Also run when a signed-in
   *  account is picked instead, which is why its presence makes those rows pickable. */
  onSignedIn?: (accountId: string) => void;
  /** Run if the chooser closes before any sign-in succeeded or an account was picked. */
  onDismissed?: () => void;
  /** Run when "Chat room (no provider)" is picked instead of an account: the chat awaiting its first send becomes a
   *  room (the multiplayer spec, section 7.3). Its presence puts that row last, under the providers. */
  onRoomChosen?: () => void;
  /** A signed-in account to list but refuse, and the reason its row reads. */
  unpickable?: UnpickableAccount;
}

/** Open the chooser, optionally saying why it was opened. */
export function openProviderChooser(intent: ProviderChooserIntent = {}): void {
  if (chooserOpen) {
    intent.signInTab?.close();
    return;
  }
  chooserOpen = true;
  chooserAccountId = intent.accountId ?? null;
  chooserLaneId = intent.laneId ?? null;
  chooserSignInTab = intent.signInTab ?? null;
  chooserOnSignedIn = intent.onSignedIn ?? null;
  chooserOnDismissed = intent.onDismissed ?? null;
  chooserUnpickable = intent.unpickable ?? null;
  chooserOnRoomChosen = intent.onRoomChosen ?? null;
  m.redraw();
}

/** Whether the chooser offers a room in place of a provider. */
export function isRoomChoiceOffered(): boolean {
  return chooserOnRoomChosen !== null;
}

/** Pick a room instead of a provider: what a finished sign-in does, with the room hook in place of the account's. */
export function pickRoom(): void {
  const run = chooserOnRoomChosen;
  chooserOnSignedIn = null;
  chooserOnDismissed = null;
  chooserOnRoomChosen = null;
  closeProviderChooser();
  run?.();
}

/** Whether the chooser was opened to pick an account, so a signed-in one can be used as is. */
export function isPickingAccount(): boolean {
  return chooserOnSignedIn !== null;
}

export function getUnpickableAccount(): UnpickableAccount | null {
  return chooserUnpickable;
}

/** Use an account that is already signed in: what a finished sign-in does, minus the sign-in. */
export function pickAccount(accountId: string): void {
  const run = chooserOnSignedIn;
  // Both hooks stand down before the close, as after a sign-in: a pick is not a dismissal.
  chooserOnSignedIn = null;
  chooserOnDismissed = null;
  closeProviderChooser();
  run?.(accountId);
}

/** The account the chooser was opened on, or null when it was opened to add a provider.
 *  Read once by the modal at init; cleared so a later open starts from the lane list. */
export function takeChooserAccountId(): string | null {
  const accountId = chooserAccountId;
  chooserAccountId = null;
  return accountId;
}

/** The lane the chooser was opened on, or null. Read once by the modal at init, like the account. */
export function takeChooserLaneId(): string | null {
  const laneId = chooserLaneId;
  chooserLaneId = null;
  return laneId;
}

/** The tab the opening click opened for the sign-in's page, or null. Read once by the modal at init, which then
 *  owns it. */
export function takeChooserSignInTab(): PendingTab | null {
  const tab = chooserSignInTab;
  chooserSignInTab = null;
  return tab;
}

export function closeProviderChooser(): void {
  if (!chooserOpen) return;
  chooserOpen = false;
  // Cleared on close as well as on open: a chooser dismissed without signing in must not
  // leave a callback armed for whoever opens it next. A sign-in hook still armed here means no
  // sign-in ran, which is what the dismissal hook is for.
  const dismissed = chooserOnSignedIn !== null ? chooserOnDismissed : null;
  chooserOnSignedIn = null;
  chooserOnDismissed = null;
  chooserUnpickable = null;
  chooserOnRoomChosen = null;
  // A chooser closed before it read what it was opened on starts no sign-in, and its tab is open on nothing.
  chooserAccountId = null;
  chooserLaneId = null;
  takeChooserSignInTab()?.close();
  dismissed?.();
  m.redraw();
}
