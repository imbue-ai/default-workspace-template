// @vitest-environment jsdom
/**
 * A render smoke test over every body branch of the provider chooser.
 *
 * The known failure in this exact file was a render-time mithril throw -- a fragment mixing
 * keyed and unkeyed vnodes -- which aborted the redraw, left the spinner from the previous
 * frame on screen, and logged NOTHING on the server. It looked like a slow request for as
 * long as anyone cared to wait. No build error, no lint error, no type error.
 *
 * So the assertions here are mostly "this renders at all". That is the bug class; anything
 * fancier would be testing the dialog's copy rather than the failure mode.
 *
 * The exception is picking a signed-in account, which hands the chosen account to the caller
 * and closes the chooser; those tests assert that behavior against the real chooser state.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.hoisted(() => {
  globalThis.requestAnimationFrame ??= ((cb: FrameRequestCallback): number =>
    setTimeout(() => cb(0), 0) as unknown as number) as typeof globalThis.requestAnimationFrame;
});

import type { Lane, ProviderAccount } from "../models/Providers";
import type { RelayAnswer } from "../models/providerRelay";

const state: {
  lanes: Lane[];
  accounts: ProviderAccount[];
  loaded: boolean;
  flow: unknown;
} = { lanes: [], accounts: [], loaded: true, flow: null };

const startFlow = vi.hoisted(() => vi.fn(async (..._args: unknown[]) => true));
const requestProviderRelay = vi.hoisted(() => vi.fn(async (..._args: unknown[]): Promise<RelayAnswer> => "relaying"));
const isProviderRelayDeclined = vi.hoisted(() => vi.fn(() => false));
const loadLanesAndAccountsWithRetry = vi.hoisted(() => vi.fn(async () => undefined));
const abortFlow = vi.hoisted(() => vi.fn());
const requestLanes = vi.hoisted(() => vi.fn());

vi.mock("../models/providerRelay", () => ({ requestProviderRelay, isProviderRelayDeclined }));

// The real module under the view's data sources, so the chooser's open/pick/close state is the
// production code rather than a stand-in for it.
vi.mock("../models/Providers", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/Providers")>()),
  getLanes: () => state.lanes,
  getAccounts: () => state.accounts,
  areLanesLoaded: () => state.loaded,
  getFlow: () => state.flow,
  loadLanesAndAccountsWithRetry,
  requestLanes,
  deleteAccount: async () => undefined,
  startFlow,
  submitCode: async () => undefined,
  submitKey: async () => undefined,
  abortFlow,
  clearFlow: () => undefined,
}));

import m from "mithril";

import { closeProviderChooser, isProviderChooserOpen, openProviderChooser } from "../models/Providers";
import type { ProviderChooserIntent, UnpickableReason } from "../models/Providers";
import {
  ADD_ANOTHER_AI_TITLE,
  MAX_SIGN_IN_PORT_DRAWS,
  MULTIPLE_SUBSCRIPTIONS_LINE,
  PASTE_STEP_LABEL,
  ProviderChooserModal,
  openReauthTab,
  openSignInTab,
  prepareReauthTab,
} from "./ProviderChooserModal";
import { framePageInShell } from "../shellConnectionFixture";
import {
  ACCOUNT_FAILING_NOTE,
  ACCOUNT_NEUTRAL_NOTE,
  FIRST_RUN_DIALOG,
  LANE_TILE_GRID,
  ROW_STACK,
} from "./providerSignInStyles";

/** Render into a real element, not just call `view()`.
 *
 * This runs under jsdom on purpose. Mithril validates the keyed/unkeyed rule during its DOM
 * DIFF, not while building vnodes -- so walking the tree `view()` returns cannot see the very
 * crash this file exists for. */
function render(): string {
  const root = document.createElement("div");
  m.render(root, m(ProviderChooserModal as never, { onClose: () => undefined }));
  return root.textContent ?? "";
}

function lane(overrides: Partial<Lane> = {}): Lane {
  return {
    id: "anthropic",
    provider_name: "Anthropic",
    subtitle: "",
    harness: "claude",
    methods: [
      {
        id: "subscription",
        label: "Claude subscription",
        description: "Sign in with your Claude account.",
        signup_url: "",
        key_hint: "",
        note: "",
        shape: "url_then_code",
        is_primary: true,
      },
    ],
    key_providers: [],
    ...overrides,
  } as Lane;
}

const PI_KEY_LANE = lane({
  id: "api-key",
  provider_name: "API key",
  harness: "pi-coding",
  methods: [
    {
      id: "api_key",
      label: "Paste a key",
      description: "Pick the provider, then paste its key.",
      signup_url: "",
      key_hint: "",
      note: "",
      shape: "paste",
      is_primary: true,
    },
  ],
  key_providers: [
    { provider_id: "groq", display: "Groq", env_var: "GROQ_API_KEY", hint: "gsk-..." },
    { provider_id: "openrouter", display: "OpenRouter", env_var: "OPENROUTER_API_KEY", hint: "sk-or-..." },
  ],
});

function account(id: string, laneId: string, label: string): ProviderAccount {
  return {
    id,
    lane: laneId,
    harness: "claude",
    provider: label,
    harness_label: "",
    seq: 1,
    name: "",
    label,
    reauth_method: "subscription",
    signed_in_at: null,
  };
}

/** Let the chooser's pending promises and the timers they schedule run. */
async function settled(): Promise<void> {
  for (let index = 0; index < 5; index += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

/** Render the chooser, click the row of ``laneId``, and return the element it is drawn into once it has settled. */
async function clickLane(laneId: string): Promise<HTMLElement> {
  const root = document.createElement("div");
  const draw = (): void => m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
  draw();
  (root.querySelector(`[data-e2e="lane-${laneId}"]`) as HTMLElement).click();
  await settled();
  draw();
  return root;
}

beforeEach(() => {
  closeProviderChooser();
  startFlow.mockReset();
  startFlow.mockResolvedValue(true);
  abortFlow.mockClear();
  requestLanes.mockClear();
  requestProviderRelay.mockReset();
  requestProviderRelay.mockResolvedValue("relaying");
  isProviderRelayDeclined.mockReset();
  isProviderRelayDeclined.mockReturnValue(false);
  vi.restoreAllMocks();
  loadLanesAndAccountsWithRetry.mockReset();
  loadLanesAndAccountsWithRetry.mockResolvedValue(undefined);
  state.lanes = [lane()];
  state.accounts = [];
  state.loaded = true;
  state.flow = null;
});

describe("the provider chooser", () => {
  it("renders the lane list", () => {
    expect(render()).toContain("Anthropic");
  });

  it("marks its card, header, and title as the dialog parts a theme styles", () => {
    const root = document.createElement("div");
    m.render(root, m(ProviderChooserModal as never, { onClose: () => undefined }));
    const card = root.querySelector('[data-part="dialog"]');
    expect(card?.getAttribute("role")).toBe("dialog");
    expect(card?.querySelector('[data-part="dialog-header"] [data-part="dialog-title"]')?.textContent).not.toBe("");
  });

  it("wears the first run's cream only when the first run's provider page opened it", () => {
    const fromPage = document.createElement("div");
    m.render(fromPage, m(ProviderChooserModal as never, { onDismiss: () => undefined, isFirstRun: true }));
    const fromElsewhere = document.createElement("div");
    m.render(fromElsewhere, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

    // On the root, which is the backdrop, so the card and a removal's confirmation inside it take it too.
    const root = fromPage.firstElementChild;
    expect(root?.classList.contains(FIRST_RUN_DIALOG)).toBe(true);
    expect(root?.classList.contains("modal-overlay")).toBe(true);
    expect(root?.querySelector('[data-part="dialog"]')).not.toBeNull();
    expect(fromElsewhere.querySelector(`.${FIRST_RUN_DIALOG}`)).toBeNull();
    expect(fromElsewhere.firstElementChild?.classList.contains("modal-overlay")).toBe(true);
  });

  it("is the first run's Add another AI once an account is connected there: the lanes alone, as the page's tiles, under a word on using several", () => {
    state.lanes = [lane({ subtitle: "Use your Claude Pro or Max subscription, or pay per token." })];
    state.accounts = [account("a1", "anthropic", "Anthropic (Claude Code)")];
    const root = document.createElement("div");
    m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined, isFirstRun: true }));

    expect(root.querySelector('[data-part="dialog-title"]')?.textContent).toBe(ADD_ANOTHER_AI_TITLE);
    expect(root.textContent).toContain(MULTIPLE_SUBSCRIPTIONS_LINE);
    // The tile's short line, not the row's long one, so every lane fits the dialog without a scroll.
    const tile = root.querySelector('[data-e2e="lane-anthropic"]');
    expect(tile?.textContent).toBe("AnthropicPro, Max or Ultra");
    expect(tile?.parentElement?.className).toBe(LANE_TILE_GRID);
    // The page lists the accounts, so the dialog does not list them again.
    expect(root.textContent).not.toContain("Signed in");
    expect(root.textContent).not.toContain("Anthropic (Claude Code)");
  });

  it("keeps its own lane list and title with nothing connected on the first run's page, and anywhere else", () => {
    const firstRunEmpty = document.createElement("div");
    m.render(firstRunEmpty, m(ProviderChooserModal as never, { onDismiss: () => undefined, isFirstRun: true }));
    state.accounts = [account("a1", "anthropic", "Anthropic (Claude Code)")];
    const elsewhere = document.createElement("div");
    m.render(elsewhere, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

    for (const root of [firstRunEmpty, elsewhere]) {
      expect(root.querySelector('[data-part="dialog-title"]')?.textContent).toBe("Pick your AI provider");
      expect(root.textContent).not.toContain(MULTIPLE_SUBSCRIPTIONS_LINE);
      expect(root.querySelector('[data-e2e="lane-anthropic"]')?.parentElement?.className).toBe(ROW_STACK);
    }
    expect(elsewhere.textContent).toContain("Signed in");
  });

  it("renders a spinner before the lanes arrive", () => {
    state.loaded = false;
    expect(render()).toContain("Loading providers");
  });

  it("renders the signed-in accounts beside the lanes", () => {
    state.accounts = [
      {
        id: "a1",
        lane: "anthropic",
        harness: "claude",
        provider: "Anthropic",
        harness_label: "Claude Code",
        seq: 1,
        name: "",
        label: "Anthropic (Claude Code)",
        reauth_method: "subscription",
        signed_in_at: null,
      },
      {
        id: "a2",
        lane: "anthropic",
        harness: "claude",
        // Second of a duplicate pair: the number rides the provider noun, which is the span
        // the row actually draws -- see `numbered_provider`.
        provider: "Anthropic 2",
        harness_label: "Claude Code",
        seq: 2,
        name: "",
        label: "Anthropic 2 (Claude Code)",
        reauth_method: "subscription",
        signed_in_at: null,
      },
    ];
    const text = render();
    expect(text).toContain("Signed in");
    expect(text).toContain("Anthropic 2 (Claude Code)");
    // Signed-in leads; the lane list follows under its own header. What you already have
    // must not sit below the fold of a long provider list.
    expect(text.indexOf("Signed in")).toBeLessThan(text.indexOf("Add more"));
    expect(text.indexOf("Anthropic 2 (Claude Code)")).toBeLessThan(text.indexOf("Add more"));
  });

  it("shows neither section header when nothing is signed in", () => {
    const text = render();
    expect(text).toContain("Anthropic");
    expect(text).not.toContain("Signed in");
    expect(text).not.toContain("Add more");
  });

  it("asks for confirmation in a layered dialog before removing an account", () => {
    state.accounts = [
      {
        id: "a1",
        lane: "anthropic",
        harness: "claude",
        provider: "Anthropic",
        harness_label: "Claude Code",
        seq: 1,
        name: "",
        label: "Anthropic (Claude Code)",
        reauth_method: "subscription",
        signed_in_at: null,
      },
    ];
    const root = document.createElement("div");
    const draw = () => m.render(root, m(ProviderChooserModal as never, { onClose: () => undefined }));
    draw();
    expect(root.textContent).not.toContain("Remove account");

    (root.querySelector('[aria-label="Remove Anthropic (Claude Code)"]') as HTMLElement).click();
    draw();
    expect(root.textContent).toContain("Remove account");
    expect(root.textContent).toContain("chats running on it stop taking messages");
    expect(root.querySelector(".destroy-dialog-btn-destroy")?.textContent).toBe("Remove");

    (root.querySelector(".destroy-dialog-btn-cancel") as HTMLElement).click();
    draw();
    expect(root.textContent).not.toContain("Remove account");
  });

  it("renders a lane whose key picker has several providers", () => {
    // The prior crash was here: a keyed option list with one unkeyed placeholder in it.
    state.lanes = [PI_KEY_LANE];
    expect(() => render()).not.toThrow();
  });

  it("renders every lane in one list without throwing", () => {
    state.lanes = [lane(), PI_KEY_LANE, lane({ id: "google", provider_name: "Gemini", harness: "antigravity" })];
    const text = render();
    expect(text).toContain("Anthropic");
    expect(text).toContain("Gemini");
    expect(text).toContain("API key");
  });

  it("renders a live flow's spinner", () => {
    state.flow = {
      flow_id: "f1",
      shape: "url_then_code",
      status: { state: "pending", detail: null, account_id: null },
    };
    expect(() => render()).not.toThrow();
  });

  it("renders a failed flow's error", () => {
    state.flow = {
      flow_id: "f1",
      shape: "url_then_code",
      status: { state: "failed", detail: "That code did not work.", account_id: null },
    };
    expect(() => render()).not.toThrow();
  });

  it("renders a finished flow", () => {
    state.flow = {
      flow_id: "f1",
      shape: "paste",
      status: { state: "ok", detail: null, account_id: "a1" },
    };
    expect(() => render()).not.toThrow();
  });
});

describe("a provider list that cannot be loaded", () => {
  it("draws the shared in-page failure state, whose Try again loads the list again", async () => {
    state.loaded = false;
    loadLanesAndAccountsWithRetry.mockRejectedValueOnce(new Error("Service Unavailable"));
    const root = document.createElement("div");
    const draw = (): void => m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
    draw();
    await settled();
    draw();

    const retry = root.querySelector(".provider-load-failed .failure-state-action");
    expect(root.querySelector(".provider-load-failed .failure-state-message")?.textContent).toBe(
      "Couldn't load the list of providers.",
    );
    expect(retry?.textContent).toBe("Try again");

    state.loaded = true;
    (retry as HTMLButtonElement).click();
    await settled();
    draw();

    expect(loadLanesAndAccountsWithRetry).toHaveBeenCalledTimes(2);
    expect(root.querySelector(".provider-load-failed")).toBeNull();
    expect(root.querySelector("[data-e2e=lane-anthropic]")).not.toBeNull();
  });
});

describe("picking a signed-in account", () => {
  const ANTHROPIC = account("a1", "anthropic", "Anthropic (Claude Code)");
  const OPENAI = account("a2", "openai", "OpenAI (Pi)");

  function mount(): { root: HTMLElement; draw: () => void } {
    const root = document.createElement("div");
    const draw = (): void => m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
    draw();
    return { root, draw };
  }

  function pickTarget(root: HTMLElement, accountId: string): HTMLButtonElement | null {
    return root.querySelector(`[data-e2e="pick-account-${accountId}"]`);
  }

  beforeEach(() => {
    state.accounts = [ANTHROPIC, OPENAI];
  });

  it("hands a working account to the caller and closes the chooser", () => {
    const onSignedIn = vi.fn();
    openProviderChooser({ onSignedIn, unpickable: { accountId: OPENAI.id, reason: "failing" } });
    const { root } = mount();

    pickTarget(root, ANTHROPIC.id)!.click();

    expect(onSignedIn).toHaveBeenCalledExactlyOnceWith(ANTHROPIC.id);
    expect(isProviderChooserOpen()).toBe(false);
    expect(startFlow).not.toHaveBeenCalled();
  });

  it("lists the failing account without letting it be picked, keeping its actions", () => {
    const onSignedIn = vi.fn();
    openProviderChooser({ onSignedIn, unpickable: { accountId: OPENAI.id, reason: "failing" } });
    const { root, draw } = mount();

    const broken = pickTarget(root, OPENAI.id)!;
    expect(broken.disabled).toBe(true);
    expect(broken.closest("div")!.textContent).toContain("Not working");
    broken.click();
    expect(onSignedIn).not.toHaveBeenCalled();
    expect(isProviderChooserOpen()).toBe(true);

    (root.querySelector('[aria-label="Remove OpenAI (Pi)"]') as HTMLElement).click();
    draw();
    expect(root.textContent).toContain("Remove account");
  });

  it("reads the note as an error only for an account the caller is leaving because it failed or ran out", () => {
    // An account is refused for unrelated reasons -- it just failed, its plan ran out, or the chat
    // already runs on it -- and only the first two are bad news, so they must not look alike.
    function noteClassFor(reason: UnpickableReason, note: string): string {
      openProviderChooser({ onSignedIn: vi.fn(), unpickable: { accountId: OPENAI.id, reason } });
      const { root } = mount();
      const row = pickTarget(root, OPENAI.id)!.closest("div")!;
      const rendered = [...row.querySelectorAll("span")].find((span) => span.textContent === note)!;
      closeProviderChooser();
      return rendered.className;
    }

    expect(noteClassFor("failing", "Not working")).toBe(ACCOUNT_FAILING_NOTE);
    expect(noteClassFor("limited", "Limit reached")).toBe(ACCOUNT_FAILING_NOTE);
    expect(noteClassFor("current", "Current")).toBe(ACCOUNT_NEUTRAL_NOTE);
  });

  it("re-authenticates rather than picks when Sign in again is pressed on a pickable row", () => {
    const onSignedIn = vi.fn();
    openProviderChooser({ onSignedIn });
    const { root } = mount();

    const row = pickTarget(root, ANTHROPIC.id)!.parentElement!;
    const signInAgain = [...row.querySelectorAll("button")].find((b) => b.textContent === "Sign in again")!;
    signInAgain.click();

    expect(startFlow).toHaveBeenCalledExactlyOnceWith("anthropic", "subscription", ANTHROPIC.id);
    expect(onSignedIn).not.toHaveBeenCalled();
  });

  it("keeps signed-in rows as plain listings when opened only to add a provider", () => {
    openProviderChooser();
    const { root } = mount();

    expect(root.textContent).toContain("Anthropic (Claude Code)");
    expect(root.querySelector('[data-e2e^="pick-account-"]')).toBeNull();
  });

  it("offers a room under the providers when opened for a chat awaiting its first send, and hands it over", () => {
    const onRoomChosen = vi.fn();
    const onDismissed = vi.fn();
    openProviderChooser({ onRoomChosen, onDismissed });
    const { root } = mount();

    const text = root.textContent ?? "";
    expect(text.indexOf("Chat room (no provider)")).toBeGreaterThan(text.indexOf("Anthropic (Claude Code)"));
    root.querySelector<HTMLButtonElement>('[data-e2e="pick-room"]')!.click();

    expect(onRoomChosen).toHaveBeenCalledOnce();
    expect(onDismissed).not.toHaveBeenCalled();
    expect(isProviderChooserOpen()).toBe(false);
    expect(startFlow).not.toHaveBeenCalled();
  });

  it("offers no room when opened to pick or add a provider", () => {
    openProviderChooser({ onSignedIn: vi.fn() });
    expect(mount().root.querySelector('[data-e2e="pick-room"]')).toBeNull();
    closeProviderChooser();

    openProviderChooser();
    expect(mount().root.querySelector('[data-e2e="pick-room"]')).toBeNull();
  });
});

describe("a sign-in finished in the browser", () => {
  const CLAUDE_RELAY_URL = "https://claude.ai/oauth/authorize?redirect_uri=http%3A%2F%2Flocalhost%3A54871%2Fcallback";
  const CHATGPT = lane({
    id: "openai",
    provider_name: "OpenAI",
    harness: "codex",
    methods: [
      {
        id: "chatgpt",
        label: "Use your ChatGPT plan (runs on Codex)",
        description: "",
        signup_url: "",
        key_hint: "",
        note: "",
        shape: "browser",
        is_primary: true,
      },
      {
        id: "device",
        label: "ChatGPT with a code",
        description: "",
        signup_url: "",
        key_hint: "",
        note: "",
        shape: "code_then_wait",
        is_primary: false,
      },
    ],
  });

  /** The Anthropic lane with its API-key method offered under the browser sign-in. */
  function anthropicWithApiKey(): Lane {
    return lane({
      methods: [
        ...lane().methods,
        {
          id: "api_key",
          label: "Use an API key",
          description: "",
          signup_url: "",
          key_hint: "",
          note: "",
          shape: "paste",
          is_primary: false,
        },
      ],
    });
  }

  function startedFlow(shape: string, relayUrl: string | null): unknown {
    return {
      flow_id: "flow-1",
      shape,
      url: "https://claude.ai/manual",
      code: null,
      relay_url: relayUrl,
      laneId: "anthropic",
      methodId: "subscription",
      accountId: null,
      status: { state: "pending", detail: null, account_id: null },
    };
  }

  it("hands the page to the desktop app and waits on the browser", async () => {
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);

    const root = await clickLane("anthropic");

    expect(requestProviderRelay).toHaveBeenCalledExactlyOnceWith(CLAUDE_RELAY_URL, "flow-1");
    expect(root.textContent).toContain("Finish signing in to Anthropic in your browser.");
    expect(root.querySelector('[data-e2e="open-sign-in-again"]')?.textContent).toBe("Try again");
  });

  it("offers reopening the page and another way in side by side while the browser is out", async () => {
    state.lanes = [anthropicWithApiKey()];
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);

    const root = await clickLane("anthropic");

    expect(root.querySelector('[data-e2e="open-sign-in-again"]')?.textContent).toBe("Try again");
    expect(root.querySelector('[data-e2e="sign-in-another-way"]')?.textContent).toBe("Try another way");
    expect(root.textContent).not.toContain(PASTE_STEP_LABEL);
  });

  it("shows Claude's paste-the-code steps when nothing relays", async () => {
    requestProviderRelay.mockResolvedValue("unavailable");
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);

    const root = await clickLane("anthropic");

    expect(root.textContent).toContain(PASTE_STEP_LABEL);
    expect(root.textContent).not.toContain("Finish signing in to Anthropic in your browser.");
  });

  it("falls back to ChatGPT's one-time code when nothing relays", async () => {
    requestProviderRelay.mockResolvedValue("unavailable");
    state.lanes = [CHATGPT];
    state.flow = startedFlow("browser", "https://auth.openai.com/oauth/authorize?state=s");

    await clickLane("openai");

    expect(startFlow).toHaveBeenCalledWith("openai", "chatgpt", undefined);
    expect(startFlow).toHaveBeenLastCalledWith("openai", "device", undefined);
  });

  it("goes straight to ChatGPT's one-time code once nothing relays, rather than starting the browser login again", async () => {
    requestProviderRelay.mockResolvedValue("unavailable");
    state.lanes = [CHATGPT];
    state.flow = startedFlow("browser", "https://auth.openai.com/oauth/authorize?state=s");
    const root = await clickLane("openai");

    (root.querySelector('[aria-label="Back"]') as HTMLElement).click();
    m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
    (root.querySelector('[data-e2e="lane-openai"]') as HTMLElement).click();
    await settled();

    expect(startFlow.mock.calls.map((call) => call[1])).toEqual(["chatgpt", "device", "device"]);
  });

  function claudeRelayUrl(port: number): string {
    return `https://claude.ai/oauth/authorize?redirect_uri=http%3A%2F%2Flocalhost%3A${port}%2Fcallback`;
  }

  /** The next sign-ins started draw these callback ports, one each, as Claude's CLI does. */
  function drawClaudePorts(...ports: number[]): void {
    for (const port of ports) {
      startFlow.mockImplementationOnce(async () => {
        state.flow = startedFlow("url_then_code", claudeRelayUrl(port));
        return true;
      });
    }
  }

  it("starts the sign-in again when its callback port is taken, and waits on the browser once a port is free", async () => {
    requestProviderRelay.mockResolvedValueOnce("port_taken");
    drawClaudePorts(41907, 52318);

    const root = await clickLane("anthropic");

    expect(startFlow.mock.calls).toEqual([
      ["anthropic", "subscription", undefined],
      ["anthropic", "subscription", undefined],
    ]);
    expect(requestProviderRelay).toHaveBeenCalledTimes(2);
    expect(root.textContent).toContain("Finish signing in to Anthropic in your browser.");
  });

  it("says it is preparing the sign-in, not opening the browser, while it draws a fresh port", async () => {
    requestProviderRelay.mockResolvedValueOnce("port_taken");
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
    startFlow.mockResolvedValueOnce(true).mockImplementationOnce(() => new Promise(() => undefined));

    const root = document.createElement("div");
    const draw = (): void => m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
    draw();
    // Let the chooser's own load settle first, since its end clears the busy flag.
    await settled();
    (root.querySelector('[data-e2e="lane-anthropic"]') as HTMLElement).click();
    await settled();
    draw();

    expect(startFlow).toHaveBeenCalledTimes(2);
    expect(root.textContent).toContain("Preparing your sign-in.");
  });

  it("draws no fresh port once the user has gone back while the desktop app answered", async () => {
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
    let answer: (relayAnswer: RelayAnswer) => void = () => undefined;
    requestProviderRelay.mockImplementationOnce(() => new Promise<RelayAnswer>((resolve) => (answer = resolve)));
    const root = await clickLane("anthropic");

    (root.querySelector('[aria-label="Back"]') as HTMLElement).click();
    answer("port_taken");
    await settled();

    expect(startFlow).toHaveBeenCalledOnce();
    expect(requestProviderRelay).toHaveBeenCalledOnce();
  });

  it("hands the desktop app no fresh draw once the user has gone back while it started", async () => {
    requestProviderRelay.mockResolvedValueOnce("port_taken");
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
    let started: () => void = () => undefined;
    startFlow
      .mockResolvedValueOnce(true)
      .mockImplementationOnce(() => new Promise<boolean>((resolve) => (started = () => resolve(true))));
    const root = await clickLane("anthropic");

    (root.querySelector('[aria-label="Back"]') as HTMLElement).click();
    abortFlow.mockClear();
    started();
    await settled();

    expect(startFlow).toHaveBeenCalledTimes(2);
    expect(requestProviderRelay).toHaveBeenCalledOnce();
    // The sign-in that started after Back belongs to nobody, so the chooser ends it.
    expect(abortFlow).toHaveBeenCalledOnce();
  });

  it("ends no sign-in after going back when a newer start, perhaps another chooser's, overtook its own", async () => {
    requestProviderRelay.mockResolvedValueOnce("port_taken");
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
    let overtaken: () => void = () => undefined;
    startFlow
      .mockResolvedValueOnce(true)
      .mockImplementationOnce(() => new Promise<boolean>((resolve) => (overtaken = () => resolve(false))));
    const root = await clickLane("anthropic");

    (root.querySelector('[aria-label="Back"]') as HTMLElement).click();
    abortFlow.mockClear();
    overtaken();
    await settled();

    expect(startFlow).toHaveBeenCalledTimes(2);
    expect(requestProviderRelay).toHaveBeenCalledOnce();
    expect(abortFlow).not.toHaveBeenCalled();
  });

  it("falls back to Claude's paste-the-code steps once every port it draws is taken", async () => {
    requestProviderRelay.mockResolvedValue("port_taken");
    drawClaudePorts(41907, 52318, 60733);

    const root = await clickLane("anthropic");

    expect(startFlow).toHaveBeenCalledTimes(MAX_SIGN_IN_PORT_DRAWS);
    expect(requestProviderRelay).toHaveBeenCalledTimes(MAX_SIGN_IN_PORT_DRAWS);
    expect(root.textContent).toContain(PASTE_STEP_LABEL);
  });

  it("falls back to ChatGPT's one-time code once a fresh sign-in lands on the port found taken", async () => {
    requestProviderRelay.mockResolvedValue("port_taken");
    state.lanes = [CHATGPT];
    state.flow = startedFlow(
      "browser",
      "https://auth.openai.com/oauth/authorize?redirect_uri=http%3A%2F%2Flocalhost%3A1455%2Fauth%2Fcallback&state=s",
    );

    await clickLane("openai");

    expect(startFlow.mock.calls.map((call) => call[1])).toEqual(["chatgpt", "chatgpt", "device"]);
    expect(requestProviderRelay).toHaveBeenCalledOnce();
  });

  describe("under a chrome that said it relays no sign-in", () => {
    /** A tab as the browser hands one back for `window.open`. */
    function blankTab() {
      return { opener: window as unknown, location: { replace: vi.fn() }, close: vi.fn() };
    }

    /** A tab the browser hands back for `window.open`, and what was done with it. */
    function browserOpensTabs() {
      const tab = blankTab();
      const open = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
      return { tab, open };
    }

    beforeEach(() => {
      isProviderRelayDeclined.mockReturnValue(true);
    });

    it("asks for no relay, opens the sign-in's page in a tab of its own at the click, and is on the code step", async () => {
      const { tab, open } = browserOpensTabs();
      state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);

      const root = await clickLane("anthropic");

      expect(requestProviderRelay).not.toHaveBeenCalled();
      expect(open).toHaveBeenCalledExactlyOnceWith("", "_blank");
      expect(tab.location.replace).toHaveBeenCalledExactlyOnceWith("https://claude.ai/manual");
      // The provider's page is another site's, and is handed no way back to this one.
      expect(tab.opener).toBeNull();
      expect(tab.close).not.toHaveBeenCalled();
      expect(root.textContent).toContain(PASTE_STEP_LABEL);
      expect(root.textContent).not.toContain("Finish signing in to Anthropic in your browser.");
    });

    it("goes straight to ChatGPT's one-time code, and shows that sign-in's page in the tab", async () => {
      const { tab } = browserOpensTabs();
      state.lanes = [CHATGPT];
      state.flow = { ...(startedFlow("code_then_wait", null) as object), url: "https://auth.openai.com/device" };

      await clickLane("openai");

      expect(startFlow).toHaveBeenCalledExactlyOnceWith("openai", "device", undefined);
      expect(requestProviderRelay).not.toHaveBeenCalled();
      expect(tab.location.replace).toHaveBeenCalledExactlyOnceWith("https://auth.openai.com/device");
    });

    it("closes the tab it opened when the sign-in does not start", async () => {
      const { tab } = browserOpensTabs();
      startFlow.mockRejectedValueOnce(new Error("the sign-in could not be started"));

      const root = await clickLane("anthropic");

      expect(tab.close).toHaveBeenCalledOnce();
      expect(tab.location.replace).not.toHaveBeenCalled();
      expect(root.textContent).toContain("the sign-in could not be started");
    });

    it("closes the tab of a click a newer click overtook, and shows the newer sign-in's page only in its own", async () => {
      const older = blankTab();
      const newer = blankTab();
      vi.spyOn(window, "open")
        .mockReturnValueOnce(older as unknown as Window)
        .mockReturnValueOnce(newer as unknown as Window);
      state.lanes = [lane(), CHATGPT];
      let overtaken: () => void = () => undefined;
      startFlow.mockImplementationOnce(() => new Promise<boolean>((resolve) => (overtaken = () => resolve(false))));
      const root = await clickLane("anthropic");

      (root.querySelector('[aria-label="Back"]') as HTMLElement).click();
      m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
      state.flow = { ...(startedFlow("code_then_wait", null) as object), url: "https://auth.openai.com/device" };
      (root.querySelector('[data-e2e="lane-openai"]') as HTMLElement).click();
      await settled();
      abortFlow.mockClear();
      overtaken();
      await settled();

      expect(older.close).toHaveBeenCalledOnce();
      expect(older.location.replace).not.toHaveBeenCalled();
      expect(newer.location.replace).toHaveBeenCalledExactlyOnceWith("https://auth.openai.com/device");
      expect(newer.close).not.toHaveBeenCalled();
      // The older start has no sign-in of its own left, and the newer one's is not ended for it.
      expect(abortFlow).not.toHaveBeenCalled();
    });

    it("closes the tab and ends the sign-in when the chooser is taken down while the sign-in is still starting", async () => {
      const { tab } = browserOpensTabs();
      state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
      let started: () => void = () => undefined;
      startFlow.mockImplementationOnce(() => new Promise<boolean>((resolve) => (started = () => resolve(true))));
      const root = await clickLane("anthropic");

      m.render(root, null);
      abortFlow.mockClear();
      started();
      await settled();

      expect(tab.location.replace).not.toHaveBeenCalled();
      expect(tab.close).toHaveBeenCalledOnce();
      // The sign-in that started after the chooser went belongs to nobody, so it is ended.
      expect(abortFlow).toHaveBeenCalledOnce();
    });

    it("leaves the link to the sign-in's page as the first step when the browser opens no tab", async () => {
      const open = vi.spyOn(window, "open").mockReturnValue(null);
      state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);

      const root = await clickLane("anthropic");

      expect(open).toHaveBeenCalledOnce();
      expect(root.querySelector('a[href="https://claude.ai/manual"]')?.textContent).toContain(
        "Open Anthropic sign-in page",
      );
      expect(root.textContent).toContain(PASTE_STEP_LABEL);
    });

    it("opens no tab for a sign-in that is a pasted key", async () => {
      const { open } = browserOpensTabs();
      state.lanes = [PI_KEY_LANE];

      await clickLane(PI_KEY_LANE.id);

      expect(open).not.toHaveBeenCalled();
    });

    it("opens the page in a tab for an account signed in again from its row", async () => {
      const { tab, open } = browserOpensTabs();
      state.accounts = [account("a1", "anthropic", "Anthropic (Claude Code)")];
      state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
      const root = document.createElement("div");
      m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

      [...root.querySelectorAll("button")].find((b) => b.textContent === "Sign in again")!.click();
      await settled();

      expect(startFlow).toHaveBeenCalledExactlyOnceWith("anthropic", "subscription", "a1");
      expect(open).toHaveBeenCalledExactlyOnceWith("", "_blank");
      expect(tab.location.replace).toHaveBeenCalledExactlyOnceWith("https://claude.ai/manual");
    });

    it("opens no tab when the chooser opens on an account by itself, which is no click", async () => {
      const { open } = browserOpensTabs();
      state.accounts = [account("a1", "anthropic", "Anthropic (Claude Code)")];
      state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
      openProviderChooser({ accountId: "a1" });
      const root = document.createElement("div");
      m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
      await settled();

      expect(startFlow).toHaveBeenCalledExactlyOnceWith("anthropic", "subscription", "a1");
      expect(open).not.toHaveBeenCalled();
    });

    /** The chooser as a click outside it opens it, drawn until its sign-in has started. */
    async function openedBy(intent: ProviderChooserIntent): Promise<HTMLElement> {
      openProviderChooser(intent);
      const root = document.createElement("div");
      const draw = (): void => m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
      draw();
      await settled();
      draw();
      return root;
    }

    it("shows a lane's sign-in page in the tab opened by the click that opened the chooser on that lane", async () => {
      const { tab, open } = browserOpensTabs();
      state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);

      const root = await openedBy({ laneId: "anthropic", signInTab: openSignInTab(lane()) });

      expect(open).toHaveBeenCalledExactlyOnceWith("", "_blank");
      expect(startFlow).toHaveBeenCalledExactlyOnceWith("anthropic", "subscription", undefined);
      expect(tab.location.replace).toHaveBeenCalledExactlyOnceWith("https://claude.ai/manual");
      expect(tab.close).not.toHaveBeenCalled();
      expect(root.textContent).toContain(PASTE_STEP_LABEL);
    });

    it("shows an account's sign-in page in the tab opened by the click that opened the chooser on that account", async () => {
      const { tab, open } = browserOpensTabs();
      state.accounts = [account("a1", "anthropic", "Anthropic (Claude Code)")];
      state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);

      await openedBy({ accountId: "a1", signInTab: openReauthTab("a1") });

      expect(open).toHaveBeenCalledExactlyOnceWith("", "_blank");
      expect(startFlow).toHaveBeenCalledExactlyOnceWith("anthropic", "subscription", "a1");
      expect(tab.location.replace).toHaveBeenCalledExactlyOnceWith("https://claude.ai/manual");
    });

    it("opens the tab for the way in that a browser-only sign-in gives way to", async () => {
      const { tab } = browserOpensTabs();
      state.lanes = [CHATGPT];
      state.flow = { ...(startedFlow("code_then_wait", null) as object), url: "https://auth.openai.com/device" };

      await openedBy({ laneId: "openai", signInTab: openSignInTab(CHATGPT) });

      expect(startFlow).toHaveBeenCalledExactlyOnceWith("openai", "device", undefined);
      expect(tab.location.replace).toHaveBeenCalledExactlyOnceWith("https://auth.openai.com/device");
    });

    it("opens no tab ahead of the chooser for a pasted key, an account not loaded, or a chrome that relays", () => {
      const { open } = browserOpensTabs();

      expect(openSignInTab(PI_KEY_LANE)).toBeNull();
      expect(openReauthTab("not-loaded")).toBeNull();
      isProviderRelayDeclined.mockReturnValue(false);
      expect(openSignInTab(lane())).toBeNull();
      expect(open).not.toHaveBeenCalled();
    });

    it("asks for the lanes ahead of the click that signs an account in again, and only under a chrome that relays none", () => {
      isProviderRelayDeclined.mockReturnValue(false);
      prepareReauthTab();
      expect(requestLanes).not.toHaveBeenCalled();

      isProviderRelayDeclined.mockReturnValue(true);
      prepareReauthTab();
      expect(requestLanes).toHaveBeenCalledOnce();
    });

    it("closes the tab when the lane it was opened for is gone once the lanes have loaded", async () => {
      const { tab } = browserOpensTabs();
      const signInTab = openSignInTab(lane());
      state.lanes = [CHATGPT];

      await openedBy({ laneId: "anthropic", signInTab });

      expect(startFlow).not.toHaveBeenCalled();
      expect(tab.close).toHaveBeenCalledOnce();
    });

    it("closes the tab of a click that finds the chooser open already, and of a chooser closed before it is drawn", () => {
      const first = blankTab();
      const second = blankTab();
      vi.spyOn(window, "open")
        .mockReturnValueOnce(first as unknown as Window)
        .mockReturnValueOnce(second as unknown as Window);

      openProviderChooser({ laneId: "anthropic", signInTab: openSignInTab(lane()) });
      openProviderChooser({ laneId: "anthropic", signInTab: openSignInTab(lane()) });
      expect(second.close).toHaveBeenCalledOnce();
      expect(first.close).not.toHaveBeenCalled();

      closeProviderChooser();
      expect(first.close).toHaveBeenCalledOnce();
    });

    it("opens the page in a tab for another way in asked for after a sign-in fails", async () => {
      const { tab, open } = browserOpensTabs();
      state.lanes = [anthropicWithApiKey()];
      state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
      const root = await clickLane("anthropic");
      state.flow = { ...(state.flow as object), status: { state: "failed", detail: "Denied.", account_id: null } };
      m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
      startFlow.mockImplementationOnce(async () => {
        state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
        return true;
      });

      (root.querySelector('[data-e2e="sign-in-another-way"]') as HTMLElement).click();
      await settled();

      expect(startFlow).toHaveBeenCalledTimes(2);
      expect(open).toHaveBeenCalledTimes(2);
      expect(tab.location.replace).toHaveBeenCalledTimes(2);
      expect(tab.close).not.toHaveBeenCalled();
    });
  });

  it("opens no tab of its own under a chrome that relays, which opens the page itself", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);

    await clickLane("anthropic");

    expect(open).not.toHaveBeenCalled();
    expect(requestProviderRelay).toHaveBeenCalledOnce();
  });

  it("starts no sign-in until a row is clicked, so opening the chooser never displaces one", async () => {
    openProviderChooser();
    const root = document.createElement("div");
    m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

    await settled();

    expect(startFlow).not.toHaveBeenCalled();
  });

  it("keeps Claude's code steps one click from the browser wait, on the same sign-in", async () => {
    state.lanes = [anthropicWithApiKey()];
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
    const root = await clickLane("anthropic");

    (root.querySelector('[data-e2e="sign-in-another-way"]') as HTMLElement).click();
    m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

    expect(root.textContent).toContain(PASTE_STEP_LABEL);
    expect(root.textContent).toContain("Use an API key");
    expect(startFlow).toHaveBeenCalledOnce();
  });

  const CHATGPT_WITH_NOTE = lane({
    ...CHATGPT,
    methods: CHATGPT.methods.map((each) =>
      each.id === "chatgpt"
        ? { ...each, note: "Turn on *the setting* in [the settings](https://example.com/settings)." }
        : each,
    ),
  });

  it("shows the browser sign-in's note while it waits on the browser", async () => {
    state.lanes = [CHATGPT_WITH_NOTE];
    state.flow = startedFlow("browser", "https://auth.openai.com/oauth/authorize?state=s");

    const root = await clickLane("openai");

    expect(root.textContent).toContain("Finish signing in to OpenAI in your browser.");
    const note = root.querySelector('[data-e2e="method-note"]');
    expect(note?.textContent?.trim()).toBe("Turn on the setting in the settings.");
    expect(note?.querySelector("em")?.textContent).toBe("the setting");
    expect(note?.querySelector("a")?.getAttribute("href")).toBe("https://example.com/settings");
  });

  it("shows Grok's page and waits for it to be approved, with nothing to type back", async () => {
    const page = "https://cursor.com/loginDeepControl?challenge=CHALLENGE&uuid=0&mode=login";
    state.lanes = [
      lane({
        id: "grok",
        provider_name: "Grok",
        harness: "grok",
        methods: [
          {
            id: "cursor",
            label: "Continue with Cursor",
            description: "",
            signup_url: "",
            key_hint: "",
            note: "",
            shape: "url_then_wait",
            is_primary: true,
          },
        ],
      }),
    ];
    state.flow = { ...(startedFlow("url_then_wait", null) as object), url: page };

    const root = await clickLane("grok");

    expect(startFlow).toHaveBeenCalledExactlyOnceWith("grok", "cursor", undefined);
    expect(requestProviderRelay).not.toHaveBeenCalled();
    expect(root.querySelector(`a[href="${page}"]`)).not.toBeNull();
    expect(root.textContent).toContain("Approve the sign-in on that page");
    expect(root.textContent).not.toContain(PASTE_STEP_LABEL);
    expect(root.querySelector("input")).toBeNull();
  });

  it("shows no note on the one-time code, which carries none of its own", async () => {
    requestProviderRelay.mockResolvedValue("unavailable");
    state.lanes = [CHATGPT_WITH_NOTE];
    state.flow = { ...(startedFlow("code_then_wait", null) as object), code: "ABCD-1234" };

    const root = await clickLane("openai");

    expect(root.textContent).toContain("ABCD-1234");
    expect(root.querySelector('[data-e2e="method-note"]')).toBeNull();
  });

  it("moves ChatGPT to its one-time code when the browser is not coming back", async () => {
    state.lanes = [CHATGPT];
    state.flow = startedFlow("browser", "https://auth.openai.com/oauth/authorize?state=s");
    const root = await clickLane("openai");

    (root.querySelector('[data-e2e="sign-in-another-way"]') as HTMLElement).click();
    await settled();

    expect(startFlow).toHaveBeenLastCalledWith("openai", "device", undefined);
  });

  it("moves to another way in when the desktop app can no longer open the page", async () => {
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
    const root = await clickLane("anthropic");
    requestProviderRelay.mockResolvedValue("unavailable");

    (root.querySelector('[data-e2e="open-sign-in-again"]') as HTMLElement).click();
    await settled();
    m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

    expect(root.textContent).toContain("Imbue Studio couldn't open the sign-in page.");
    expect(root.textContent).toContain(PASTE_STEP_LABEL);
  });

  it("starts nothing when the desktop app's late answer to Try again comes after the user went back", async () => {
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
    const root = await clickLane("anthropic");
    let answer: (relayAnswer: RelayAnswer) => void = () => undefined;
    requestProviderRelay.mockImplementationOnce(() => new Promise<RelayAnswer>((resolve) => (answer = resolve)));

    (root.querySelector('[data-e2e="open-sign-in-again"]') as HTMLElement).click();
    (root.querySelector('[aria-label="Back"]') as HTMLElement).click();
    // What the real abortFlow does to the live flow.
    state.flow = null;
    answer("unavailable");
    await settled();

    expect(startFlow).toHaveBeenCalledOnce();
  });

  it("keeps waiting on the browser when Try again is clicked twice and the first ask is cut short", async () => {
    state.lanes = [CHATGPT];
    state.flow = startedFlow("browser", "https://auth.openai.com/oauth/authorize?state=s");
    const root = await clickLane("openai");
    let cutShort: (relayAnswer: RelayAnswer) => void = () => undefined;
    requestProviderRelay.mockImplementationOnce(() => new Promise<RelayAnswer>((resolve) => (cutShort = resolve)));

    const tryAgain = root.querySelector('[data-e2e="open-sign-in-again"]') as HTMLElement;
    tryAgain.click();
    tryAgain.click();
    // What the real requestProviderRelay does to an ask a newer one replaced.
    cutShort("unavailable");
    await settled();
    m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

    expect(startFlow).toHaveBeenCalledOnce();
    expect(root.textContent).toContain("Finish signing in to OpenAI in your browser.");
  });

  it.each<RelayAnswer>(["unavailable", "port_taken"])(
    "stops offering ChatGPT's browser sign-in once the desktop app answers Try again with %s",
    async (refusal) => {
      state.lanes = [CHATGPT];
      state.flow = startedFlow("browser", "https://auth.openai.com/oauth/authorize?state=s");
      const root = await clickLane("openai");
      requestProviderRelay.mockResolvedValue(refusal);

      (root.querySelector('[data-e2e="open-sign-in-again"]') as HTMLElement).click();
      await settled();
      m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

      expect(startFlow).toHaveBeenLastCalledWith("openai", "device", undefined);
      expect(root.textContent).not.toContain("Use your ChatGPT plan (runs on Codex)");
    },
  );

  it("offers another way in after a sign-in fails", async () => {
    state.lanes = [CHATGPT];
    state.flow = startedFlow("browser", "https://auth.openai.com/oauth/authorize?state=s");
    const root = await clickLane("openai");
    state.flow = { ...(state.flow as object), status: { state: "failed", detail: "Denied.", account_id: null } };
    m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

    (root.querySelector('[data-e2e="sign-in-another-way"]') as HTMLElement).click();
    await settled();

    expect(startFlow).toHaveBeenLastCalledWith("openai", "device", undefined);
  });

  it("offers Claude's code steps after a sign-in fails, rather than the browser again", async () => {
    state.lanes = [anthropicWithApiKey()];
    state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
    const root = await clickLane("anthropic");
    state.flow = { ...(state.flow as object), status: { state: "failed", detail: "Denied.", account_id: null } };
    m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
    requestProviderRelay.mockClear();
    startFlow.mockImplementationOnce(async () => {
      state.flow = startedFlow("url_then_code", CLAUDE_RELAY_URL);
      return true;
    });

    (root.querySelector('[data-e2e="sign-in-another-way"]') as HTMLElement).click();
    await settled();
    m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

    expect(startFlow).toHaveBeenLastCalledWith("anthropic", "subscription", undefined);
    expect(requestProviderRelay).not.toHaveBeenCalled();
    expect(root.textContent).toContain(PASTE_STEP_LABEL);
  });

  it("signs an API-key account in again with a key, not a browser sign-in", () => {
    state.lanes = [anthropicWithApiKey()];
    state.accounts = [{ ...account("a1", "anthropic", "Anthropic (Claude Code)"), reauth_method: "api_key" }];
    const root = document.createElement("div");
    m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));

    [...root.querySelectorAll("button")].find((b) => b.textContent === "Sign in again")!.click();

    expect(startFlow).toHaveBeenCalledExactlyOnceWith("anthropic", "api_key", "a1");
  });
});

describe("the key field", () => {
  /** A lane signed in to by pasting a key alone, whose method describes the key with ``keyHint``. */
  function keyLane(keyHint: string): Lane {
    return lane({
      id: "google",
      provider_name: "Gemini",
      harness: "antigravity",
      methods: [
        {
          id: "api_key",
          label: "Use an API key",
          description: "",
          signup_url: "",
          key_hint: keyHint,
          note: "",
          shape: "paste",
          is_primary: true,
        },
      ],
    });
  }

  async function keyFieldPlaceholder(chosen: Lane): Promise<string | null> {
    state.lanes = [chosen];
    const root = await clickLane(chosen.id);
    return (root.querySelector('[data-e2e="api-key-input"]') as HTMLInputElement).getAttribute("placeholder");
  }

  it("shows what the method says a key looks like", async () => {
    expect(await keyFieldPlaceholder(keyLane("AIza..."))).toBe("AIza...");
  });

  it("asks for a key in words when the method says nothing about its shape", async () => {
    expect(await keyFieldPlaceholder(keyLane(""))).toBe("Paste your key");
  });

  it("shows the hint of the key provider a lane names over its method's", async () => {
    const onlyGroq = { ...PI_KEY_LANE, key_providers: [PI_KEY_LANE.key_providers[0]] };
    expect(await keyFieldPlaceholder(onlyGroq)).toBe("gsk-...");
  });

  it("asks for a key in words until a provider is picked on a lane with several", async () => {
    expect(await keyFieldPlaceholder(PI_KEY_LANE)).toBe("Paste your key");
  });
});

describe("a failure on the chooser's screens", () => {
  async function mounted(): Promise<{ root: HTMLElement; draw: () => void }> {
    const root = document.createElement("div");
    const draw = (): void => m.render(root, m(ProviderChooserModal as never, { onDismiss: () => undefined }));
    draw();
    await settled();
    draw();
    return { root, draw };
  }

  /** What mithril rejects with for a non-2xx answer. */
  function rejection(code: number, response: unknown, message = "null"): Error {
    return Object.assign(new Error(message), { code, response });
  }

  /** The part of a failure screen that scrolls: the body holding its status. */
  function scrollingBodyOf(root: HTMLElement): Element {
    const body = root.querySelector("[data-e2e='status-error']")?.closest(".overflow-y-auto") ?? null;
    expect(body).not.toBeNull();
    return body!;
  }

  it("says the providers couldn't be loaded, with the status behind See details", async () => {
    state.loaded = false;
    loadLanesAndAccountsWithRetry.mockRejectedValue(rejection(500, null));
    const shell = framePageInShell(true);

    const { root } = await mounted();

    expect(root.textContent).toContain("Couldn't load the list of providers.");
    expect(root.querySelector(".see-details-text")?.textContent).toBe("HTTP 500");
    (root.querySelector(".report-bug") as HTMLElement).click();
    expect(shell.posted("shell:report-bug")).toEqual([
      {
        type: "shell:report-bug",
        message: "Couldn't load the list of providers.",
        details: "HTTP 500",
      },
    ]);
    shell.release();
  });

  it("offers Try again and Report a bug for a failed load whose providers were already listed", async () => {
    state.loaded = true;
    loadLanesAndAccountsWithRetry.mockRejectedValueOnce(rejection(500, { detail: "Internal server error: boom" }));
    const shell = framePageInShell(true);

    const { root, draw } = await mounted();

    expect(root.textContent).toContain("Couldn't load the list of providers.");
    expect(root.querySelector(".see-details-text")?.textContent).toContain("Internal server error: boom");
    (root.querySelector(".report-bug") as HTMLElement).click();
    expect(shell.posted("shell:report-bug")).toHaveLength(1);
    (root.querySelector(".provider-load-failed .failure-state-action") as HTMLButtonElement).click();
    await settled();
    draw();
    expect(loadLanesAndAccountsWithRetry).toHaveBeenCalledTimes(2);
    expect(root.textContent).not.toContain("Couldn't load the list of providers");
    shell.release();
  });

  it("keeps a failure screen's buttons out of the scrolling body, so opening See details cannot push them away", async () => {
    startFlow.mockRejectedValue(rejection(500, { detail: "a long reason" }));
    const { root, draw } = await mounted();

    (root.querySelector('[data-e2e="lane-anthropic"]') as HTMLElement).click();
    await settled();
    draw();

    const tryAgain = [...root.querySelectorAll("button")].find((button) => button.textContent === "Try again");
    expect(tryAgain).toBeDefined();
    expect(scrollingBodyOf(root).contains(tryAgain!)).toBe(false);
  });

  it("says the workspace didn't answer when the provider list got a gateway answer", async () => {
    state.loaded = false;
    loadLanesAndAccountsWithRetry.mockRejectedValue(rejection(502, null, "Bad Gateway"));

    const { root } = await mounted();

    expect(root.textContent).toContain("The workspace didn't answer.");
    expect(root.textContent).not.toContain("Report a bug");
  });

  it("shows the server's sentence for a sign-in that could not start, with its reason behind See details", async () => {
    startFlow.mockRejectedValue(
      rejection(400, {
        detail: "Timed out waiting for the sign-in details.",
        user_facing_message: "Imbue Studio couldn't start the sign-in.",
      }),
    );
    const shell = framePageInShell(true);
    const { root, draw } = await mounted();

    (root.querySelector('[data-e2e="lane-anthropic"]') as HTMLElement).click();
    await settled();
    draw();

    expect(root.textContent).toContain("That didn't work");
    expect(root.textContent).toContain("Imbue Studio couldn't start the sign-in.");
    expect(root.textContent).toContain("Report a bug");
    expect(root.querySelector(".see-details-text")?.textContent).toContain(
      "Timed out waiting for the sign-in details.",
    );
    shell.release();
  });

  it("offers an agent for a failed sign-in only while an account is signed in, for the agent to run on", async () => {
    startFlow.mockRejectedValue(
      rejection(400, {
        detail: "Timed out waiting for the sign-in details.",
        user_facing_message: "Imbue Studio couldn't start the sign-in.",
      }),
    );
    const shell = framePageInShell(true);
    const { root, draw } = await mounted();
    (root.querySelector('[data-e2e="lane-anthropic"]') as HTMLElement).click();
    await settled();
    draw();

    // Nothing is signed in, so no agent could take the ask.
    expect(root.querySelector(".ask-agent-to-fix")).toBeNull();
    expect(root.querySelector(".report-bug")).not.toBeNull();

    state.accounts = [account("a1", "openai", "OpenAI (Codex)")];
    draw();
    expect(root.querySelector(".report-bug")).toBeNull();
    (root.querySelector(".ask-agent-to-fix") as HTMLElement).click();
    const [ask] = shell.posted("shell:ask-agent");
    expect(String(ask?.text)).toMatch(
      /^Imbue Studio showed the user this failure: Imbue Studio couldn't start the sign-in\.\n/,
    );
    expect(String(ask?.text)).toContain("Timed out waiting for the sign-in details.");
    shell.release();
  });

  it("words a sign-in refused with no reason itself, never as the rejection's own text", async () => {
    startFlow.mockRejectedValue(rejection(500, null));
    const { root, draw } = await mounted();

    (root.querySelector('[data-e2e="lane-anthropic"]') as HTMLElement).click();
    await settled();
    draw();

    expect(root.textContent).toContain("The sign-in didn't complete.");
    expect(root.querySelector("[data-e2e='status-error'] p")?.textContent).not.toBe("null");
  });

  it("leads a failed sign-in's buttons with Try again, the only primary, then the ask", async () => {
    startFlow.mockRejectedValue(rejection(500, null));
    const shell = framePageInShell(true);
    state.accounts = [account("a1", "openai", "OpenAI (Codex)")];
    const { root, draw } = await mounted();

    (root.querySelector('[data-e2e="lane-anthropic"]') as HTMLElement).click();
    await settled();
    draw();

    const footer = [...root.querySelectorAll("button")].filter((button) =>
      ["Try again", "Ask an agent to fix this"].includes(button.textContent ?? ""),
    );
    expect(footer.map((button) => [button.textContent, button.getAttribute("data-variant")])).toEqual([
      ["Try again", "primary"],
      ["Ask an agent to fix this", "secondary"],
    ]);
    shell.release();
  });

  it("keeps a failed flow's provider words behind See details", async () => {
    state.flow = {
      flow_id: "f1",
      shape: "url_then_code",
      status: {
        state: "failed",
        detail: "Anthropic didn't accept that sign-in. If it fails again, use a different provider.",
        details: "the callback did not match",
        account_id: null,
      },
    };
    const { root, draw } = await mounted();
    (root.querySelector('[data-e2e="lane-anthropic"]') as HTMLElement).click();
    await settled();
    draw();

    expect(root.textContent).toContain("Anthropic didn't accept that sign-in.");
    expect(root.querySelector(".see-details-text")?.textContent).toBe("the callback did not match");
  });
});
