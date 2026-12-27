// @vitest-environment jsdom
//
// A terminal sign-in polls on `window.setInterval`, which the sign-in tests below drive.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Capture mithril's request so the test drives the backend without a real network
// call. redraw is a no-op; apiUrl is identity so URLs are predictable.
const { mockRequest } = vi.hoisted(() => ({ mockRequest: vi.fn() }));
vi.mock("mithril", () => ({ default: { request: mockRequest, redraw: vi.fn() } }));
vi.mock("@imbue/workspace-ui/src/base-path", () => ({ apiUrl: (path: string) => path }));

import m from "mithril";
import { FIRST_RUN_EXIT_COVER_MS } from "@imbue/workspace-ui/src/embed";
import { RECONNECT_BASE_MS } from "@imbue/workspace-ui/src/models/backoff";
import {
  clearFlow,
  closeProviderChooser,
  finishFirstRunProviderStep,
  noteFirstRunProviderStepShown,
  getAccounts,
  getFlow,
  isProviderChooserOpen,
  loadAccounts,
  loadAccountsWithRetry,
  onFirstRunProviderStepDoneElsewhere,
  openProviderChooser,
  pickAccount,
  startFlow,
  submitKey,
} from "./Providers";

const ACCOUNTS_BODY = {
  accounts: [{ id: "acct-1", lane: "claude", harness: "claude", provider: "Anthropic", name: "" }],
  mru: "acct-1",
};

describe("loadAccountsWithRetry", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    mockRequest.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("loads immediately when the first fetch succeeds", async () => {
    mockRequest.mockResolvedValueOnce(ACCOUNTS_BODY);

    await loadAccountsWithRetry();

    expect(mockRequest).toHaveBeenCalledTimes(1);
    expect(getAccounts().map((account) => account.id)).toEqual(["acct-1"]);
  });

  it("retries a failing fetch until the backend answers", async () => {
    mockRequest
      .mockRejectedValueOnce(new Error("backend still booting"))
      .mockRejectedValueOnce(new Error("backend still booting"))
      .mockResolvedValueOnce(ACCOUNTS_BODY);

    const settled = vi.fn();
    void loadAccountsWithRetry().then(settled);

    // One failed attempt so far; the retry is waiting out its backoff delay.
    await vi.advanceTimersByTimeAsync(0);
    expect(mockRequest).toHaveBeenCalledTimes(1);
    expect(settled).not.toHaveBeenCalled();

    // Each advance covers exactly one attempt's jittered worst case (base * 2^attempt
    // * 1.2 jitter), so the retries are observed firing one at a time.
    await vi.advanceTimersByTimeAsync(RECONNECT_BASE_MS * 1.3);
    expect(mockRequest).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(RECONNECT_BASE_MS * 2 * 1.3);
    expect(mockRequest).toHaveBeenCalledTimes(3);
    expect(settled).toHaveBeenCalled();
    expect(getAccounts().map((account) => account.id)).toEqual(["acct-1"]);
  });
});

describe("loadLanesAndAccountsWithRetry", () => {
  // A fresh module per test: whether the lanes have loaded is module state.
  let providers: typeof import("./Providers");
  const LANES_BODY = { lanes: [{ id: "anthropic", provider_name: "Anthropic", methods: [], key_providers: [] }] };

  function requestFailure(code: number): Error {
    return Object.assign(new Error(`request failed with ${code}`), { code });
  }

  function lanesRequestCount(): number {
    return mockRequest.mock.calls.filter(([args]) => args.url === "/api/lanes").length;
  }

  beforeEach(async () => {
    vi.useFakeTimers();
    mockRequest.mockReset();
    vi.resetModules();
    providers = await import("./Providers");
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("asks again after the workspace connection drops, and loads the lanes once it is back", async () => {
    mockRequest
      .mockRejectedValueOnce(requestFailure(503))
      .mockResolvedValueOnce(LANES_BODY)
      .mockResolvedValueOnce(ACCOUNTS_BODY);
    const outcome = providers.loadLanesAndAccountsWithRetry().then(
      () => "loaded",
      (error: Error) => error,
    );

    await vi.advanceTimersByTimeAsync(RECONNECT_BASE_MS * 1.3);

    expect(await outcome).toBe("loaded");
    expect(lanesRequestCount()).toBe(2);
    expect(providers.areLanesLoaded()).toBe(true);
    expect(providers.getLanes().map((lane) => lane.id)).toEqual(["anthropic"]);
    expect(providers.getAccounts().map((account) => account.id)).toEqual(["acct-1"]);
  });

  it("gives up after five failed attempts and passes on the last failure", async () => {
    mockRequest.mockRejectedValue(requestFailure(502));
    const outcome = providers.loadLanesAndAccountsWithRetry().then(
      () => "loaded",
      (error: Error) => error,
    );

    await vi.advanceTimersByTimeAsync(RECONNECT_BASE_MS * (1 + 2 + 4 + 8) * 1.3);

    expect(await outcome).toMatchObject({ code: 502 });
    expect(lanesRequestCount()).toBe(5);
    expect(providers.areLanesLoaded()).toBe(false);
  });

  it("loads the lanes alone when they are asked for ahead of a chooser, once however often they are asked for", async () => {
    mockRequest.mockResolvedValue(LANES_BODY);

    providers.requestLanes();
    providers.requestLanes();
    await vi.advanceTimersByTimeAsync(0);
    providers.requestLanes();

    expect(mockRequest).toHaveBeenCalledTimes(1);
    expect(lanesRequestCount()).toBe(1);
    expect(providers.getLanes().map((lane) => lane.id)).toEqual(["anthropic"]);
  });

  it("gives up asking ahead of a chooser after five failures, and leaves the chooser's own load to ask", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    mockRequest.mockRejectedValue(requestFailure(502));

    providers.requestLanes();
    await vi.advanceTimersByTimeAsync(RECONNECT_BASE_MS * (1 + 2 + 4 + 8) * 1.3);
    providers.requestLanes();
    await vi.advanceTimersByTimeAsync(0);

    expect(lanesRequestCount()).toBe(5);
    expect(warn).toHaveBeenCalledOnce();
    mockRequest.mockReset();
    mockRequest.mockResolvedValueOnce(LANES_BODY).mockResolvedValueOnce(ACCOUNTS_BODY);
    await providers.loadLanesAndAccountsWithRetry();
    expect(providers.areLanesLoaded()).toBe(true);
    warn.mockRestore();
  });
});

describe("whenAccountsReadyToChoose", () => {
  // A fresh module per test: the first account read it waits for is module state.
  let providers: typeof import("./Providers");

  beforeEach(async () => {
    mockRequest.mockReset();
    vi.resetModules();
    providers = await import("./Providers");
  });

  it("settles only once the account list has been read, so a new chat never decides on the empty list", async () => {
    let answer: (body: typeof ACCOUNTS_BODY) => void = () => {};
    mockRequest.mockReturnValueOnce(new Promise((resolve) => (answer = resolve))).mockResolvedValueOnce(ACCOUNTS_BODY);
    const settled = vi.fn();
    const ready = providers.whenAccountsReadyToChoose().then(settled);

    const loading = providers.loadAccounts();
    await Promise.resolve();
    expect(settled).not.toHaveBeenCalled();
    expect(providers.getSelectedAccount()).toBeNull();

    answer(ACCOUNTS_BODY);
    await loading;
    await ready;
    expect(settled).toHaveBeenCalledOnce();
    expect(mockRequest).toHaveBeenCalledTimes(2);
    expect(providers.getSelectedAccount()?.id).toBe("acct-1");
  });

  it("reads the list again when the first read named no account, so a sign-in on another page counts", async () => {
    mockRequest.mockResolvedValueOnce({ accounts: [], mru: null }).mockResolvedValueOnce(ACCOUNTS_BODY);
    await providers.loadAccounts();
    expect(providers.getSelectedAccount()).toBeNull();

    await providers.whenAccountsReadyToChoose();

    expect(mockRequest).toHaveBeenCalledTimes(2);
    expect(providers.getSelectedAccount()?.id).toBe("acct-1");
  });

  it("reads the list again when it names an account, so a sign-out on another page counts", async () => {
    mockRequest.mockResolvedValueOnce(ACCOUNTS_BODY).mockResolvedValueOnce({ accounts: [], mru: null });
    await providers.loadAccounts();

    await providers.whenAccountsReadyToChoose();

    expect(mockRequest).toHaveBeenCalledTimes(2);
    expect(providers.getSelectedAccount()).toBeNull();
  });

  it("chooses from the list it has when the second read fails", async () => {
    mockRequest.mockResolvedValueOnce({ accounts: [], mru: null }).mockRejectedValueOnce(new Error("offline"));
    await providers.loadAccounts();

    await expect(providers.whenAccountsReadyToChoose()).resolves.toBeUndefined();
    expect(providers.getSelectedAccount()).toBeNull();
  });
});

describe("startFlow", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    mockRequest.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("holds no flow while the next sign-in is being started", async () => {
    // Picking a method under "Other ways to sign in" starts a second flow, and the paste
    // screen renders before that flow exists. A flow held across the window belongs to the
    // method just left -- the server has already dropped it, and it took a code, not a key --
    // so anything submitted there is refused.
    mockRequest.mockResolvedValueOnce({
      flow_id: "flow-subscription",
      shape: "code_then_wait",
      url: "https://example.invalid/login",
      code: "ABCD-1234",
    });
    await startFlow("anthropic", "subscription");
    expect(getFlow()?.flow_id).toBe("flow-subscription");

    let arrive: (value: unknown) => void = () => {};
    mockRequest.mockReturnValueOnce(
      new Promise((resolve) => {
        arrive = resolve;
      }),
    );
    const started = startFlow("anthropic", "api_key");

    expect(getFlow()).toBeNull();

    arrive({ flow_id: "flow-api-key", shape: "paste", url: null, code: null });
    await started;
    expect(getFlow()?.flow_id).toBe("flow-api-key");
  });

  it("says whether the flow it started is the live one, which a newer start overtakes", async () => {
    let arriveOlder: (value: unknown) => void = () => {};
    mockRequest.mockReturnValueOnce(
      new Promise((resolve) => {
        arriveOlder = resolve;
      }),
    );
    const older = startFlow("anthropic", "subscription");
    mockRequest.mockResolvedValueOnce({ flow_id: "flow-newer", shape: "paste", url: null, code: null });
    const newer = startFlow("anthropic", "api_key");

    expect(await newer).toBe(true);
    arriveOlder({ flow_id: "flow-older", shape: "code_then_wait", url: null, code: "ABCD-1234" });
    expect(await older).toBe(false);
    expect(getFlow()?.flow_id).toBe("flow-newer");
  });
});

describe("a sign-in on a page that goes away", () => {
  const keepaliveFetch = vi.fn(() => Promise.resolve());

  beforeEach(() => {
    vi.useFakeTimers();
    mockRequest.mockReset();
    keepaliveFetch.mockClear();
    vi.stubGlobal("fetch", keepaliveFetch);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("is abandoned by a request that leaves with the page, and polled no more", async () => {
    mockRequest.mockResolvedValueOnce({
      flow_id: "flow-grok",
      shape: "url_then_wait",
      url: "https://cursor.com/loginDeepControl",
      code: null,
      relay_url: null,
    });
    await startFlow("grok", "cursor");
    mockRequest.mockClear();

    window.dispatchEvent(new Event("pagehide"));
    vi.advanceTimersByTime(10_000);

    expect(keepaliveFetch).toHaveBeenCalledExactlyOnceWith("/api/accounts/flow/flow-grok", {
      method: "DELETE",
      keepalive: true,
    });
    expect(getFlow()).toBeNull();
    expect(mockRequest).not.toHaveBeenCalled();
  });
});

describe("the provider chooser's hooks", () => {
  // A seeded chat's first send waits on the chooser: the sign-in hook launches it, the
  // dismissal hook puts the message back. Which one runs decides whether the message is sent
  // once, twice, or lost.
  beforeEach(() => {
    mockRequest.mockReset();
  });

  afterEach(() => {
    closeProviderChooser();
  });

  it("runs the dismissal hook once when it closes with the sign-in hook still armed", () => {
    const onSignedIn = vi.fn();
    const onDismissed = vi.fn();
    openProviderChooser({ onSignedIn, onDismissed });
    expect(isProviderChooserOpen()).toBe(true);

    closeProviderChooser();

    expect(onDismissed).toHaveBeenCalledTimes(1);
    expect(onSignedIn).not.toHaveBeenCalled();
    // A second close of a closed chooser, and a chooser opened without hooks, run nothing.
    closeProviderChooser();
    openProviderChooser();
    closeProviderChooser();
    expect(onDismissed).toHaveBeenCalledTimes(1);
  });

  it("runs the sign-in hook when a sign-in lands, and the close that follows runs no dismissal", async () => {
    const onSignedIn = vi.fn();
    const onDismissed = vi.fn();
    openProviderChooser({ onSignedIn, onDismissed });
    // A paste flow: nothing polls, the submitted key settles it.
    mockRequest.mockResolvedValueOnce({ flow_id: "flow-api-key", shape: "paste", url: null, code: null });
    await startFlow("anthropic", "api_key");
    mockRequest
      .mockResolvedValueOnce({ state: "ok", detail: null, account_id: "acct-1" })
      .mockResolvedValueOnce(ACCOUNTS_BODY);

    await submitKey("sk-test", null);

    expect(onSignedIn).toHaveBeenCalledWith("acct-1");
    expect(onDismissed).not.toHaveBeenCalled();
    closeProviderChooser();
    expect(onDismissed).not.toHaveBeenCalled();
    expect(onSignedIn).toHaveBeenCalledTimes(1);
  });

  it("runs the sign-in hook when a signed-in account is picked, and the close that follows runs no dismissal", () => {
    const onSignedIn = vi.fn();
    const onDismissed = vi.fn();
    openProviderChooser({ onSignedIn, onDismissed });

    pickAccount("acct-1");

    expect(isProviderChooserOpen()).toBe(false);
    expect(onSignedIn).toHaveBeenCalledWith("acct-1");
    expect(onDismissed).not.toHaveBeenCalled();
    closeProviderChooser();
    expect(onDismissed).not.toHaveBeenCalled();
    expect(onSignedIn).toHaveBeenCalledTimes(1);
  });
});

describe("a chooser waiting on a first account, when one is signed in elsewhere", () => {
  const NO_ACCOUNTS_BODY = { accounts: [], mru: null, default: null };

  beforeEach(async () => {
    mockRequest.mockReset();
    clearFlow();
    mockRequest.mockResolvedValueOnce(NO_ACCOUNTS_BODY);
    await loadAccounts();
  });

  afterEach(() => {
    closeProviderChooser();
    clearFlow();
  });

  it("ends on that account, as its own sign-in would, rather than offering to sign it in again", async () => {
    const onSignedIn = vi.fn();
    const onDismissed = vi.fn();
    openProviderChooser({ onSignedIn, onDismissed });
    mockRequest.mockResolvedValueOnce(ACCOUNTS_BODY);

    await loadAccounts();

    expect(isProviderChooserOpen()).toBe(false);
    expect(onSignedIn).toHaveBeenCalledWith("acct-1");
    expect(onDismissed).not.toHaveBeenCalled();
  });

  it("stays open when it was opened to add a provider, not to pick one", async () => {
    openProviderChooser();
    mockRequest.mockResolvedValueOnce(ACCOUNTS_BODY);

    await loadAccounts();

    expect(isProviderChooserOpen()).toBe(true);
  });

  it("leaves a sign-in under way in the chooser to finish on its own account", async () => {
    const onSignedIn = vi.fn();
    openProviderChooser({ onSignedIn });
    mockRequest.mockResolvedValueOnce({ flow_id: "flow-api-key", shape: "paste", url: null, code: null });
    await startFlow("anthropic", "api_key");
    mockRequest.mockResolvedValueOnce(ACCOUNTS_BODY);

    await loadAccounts();

    expect(isProviderChooserOpen()).toBe(true);
    expect(onSignedIn).not.toHaveBeenCalled();
  });
});

describe("the first run's provider step, told to the backend", () => {
  beforeEach(() => {
    mockRequest.mockReset();
    mockRequest.mockResolvedValue({});
    localStorage.clear();
  });

  it("names the client the shell framed the page in, shown and left, and no client when the page was told none", async () => {
    await noteFirstRunProviderStepShown("client 1");
    await finishFirstRunProviderStep("client 1");
    await noteFirstRunProviderStepShown("");
    await finishFirstRunProviderStep("");

    expect(mockRequest.mock.calls.map(([options]) => options)).toEqual([
      { method: "POST", url: "/api/first-run/provider-step/shown?client_id=client%201" },
      { method: "POST", url: "/api/first-run/provider-step/done?client_id=client%201" },
      { method: "POST", url: "/api/first-run/provider-step/shown" },
      { method: "POST", url: "/api/first-run/provider-step/done" },
    ]);
  });
});

describe("the first run's provider step, across frames", () => {
  beforeEach(() => {
    mockRequest.mockReset();
    localStorage.clear();
  });

  it("tells the app's other frames when the owner leaves the provider page, and only then", async () => {
    const onDone = vi.fn();
    onFirstRunProviderStepDoneElsewhere(onDone);
    window.dispatchEvent(new StorageEvent("storage", { key: "chat:rail-width", newValue: "300" }));
    expect(onDone).not.toHaveBeenCalled();

    mockRequest.mockResolvedValueOnce({});
    await finishFirstRunProviderStep("");
    const written = localStorage.getItem("first-run-provider-step-done");
    expect(written).not.toBeNull();

    // The write reaches the other frames as a storage event; jsdom does not raise it for the writer, so it is raised
    // here as the browser raises it in a sibling frame.
    window.dispatchEvent(new StorageEvent("storage", { key: "first-run-provider-step-done", newValue: written }));
    expect(onDone).toHaveBeenCalledTimes(1);
  });
});

describe("whether the first run's provider page still covers a page under it", () => {
  // A fresh module per test: the step and the page's exit are module state.
  let providers: typeof import("./Providers");

  /** Read the accounts with the provider step owed or not, as the page does when they change. */
  async function readAccounts(isStepPending: boolean): Promise<void> {
    mockRequest.mockResolvedValueOnce({ ...ACCOUNTS_BODY, is_first_run_provider_step_pending: isStepPending });
    await providers.loadAccounts();
  }

  beforeEach(async () => {
    vi.useFakeTimers();
    mockRequest.mockReset();
    vi.mocked(m.redraw).mockClear();
    sessionStorage.clear();
    vi.resetModules();
    providers = await import("./Providers");
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("is up while the step is owed, and down at once when it ends with no chrome washing the exit", async () => {
    await readAccounts(true);
    expect(providers.isFirstRunProviderPageUp()).toBe(true);

    await readAccounts(false);
    expect(providers.isFirstRunProviderPageUp()).toBe(false);
  });

  it("stays up for the chrome's cover time when the step ends under a chrome that washes the exit", async () => {
    providers.noteFirstRunExitWashed(true);
    await readAccounts(true);

    await readAccounts(false);
    expect(providers.isFirstRunProviderStepPending()).toBe(false);
    expect(providers.isFirstRunProviderPageUp()).toBe(true);

    vi.advanceTimersByTime(FIRST_RUN_EXIT_COVER_MS - 1);
    expect(providers.isFirstRunProviderPageUp()).toBe(true);
    expect(m.redraw).not.toHaveBeenCalled();

    vi.advanceTimersByTime(1);
    expect(providers.isFirstRunProviderPageUp()).toBe(false);
    expect(m.redraw).toHaveBeenCalledTimes(1);
  });

  it("comes down at once under a chrome that took back its word on washing the exit", async () => {
    providers.noteFirstRunExitWashed(true);
    providers.noteFirstRunExitWashed(false);
    await readAccounts(true);

    await readAccounts(false);
    expect(providers.isFirstRunProviderPageUp()).toBe(false);
  });

  it("was never up for a page loaded after the step ended", async () => {
    providers.noteFirstRunExitWashed(true);

    await readAccounts(false);
    expect(providers.isFirstRunProviderPageUp()).toBe(false);
  });

  it("comes down as soon as another frame says the owner left it, ahead of this page's next read of the accounts", async () => {
    await readAccounts(true);
    providers.followFirstRunProviderStepElsewhere();

    window.dispatchEvent(new StorageEvent("storage", { key: "chat:rail-width", newValue: "300" }));
    expect(providers.isFirstRunProviderPageUp()).toBe(true);

    window.dispatchEvent(new StorageEvent("storage", { key: "first-run-provider-step-done", newValue: "1" }));
    expect(providers.isFirstRunProviderPageUp()).toBe(false);
    expect(m.redraw).toHaveBeenCalled();
  });

  it("counts the chrome's cover time from that frame's word, not from the read that agrees with it later", async () => {
    providers.noteFirstRunExitWashed(true);
    await readAccounts(true);
    providers.followFirstRunProviderStepElsewhere();

    window.dispatchEvent(new StorageEvent("storage", { key: "first-run-provider-step-done", newValue: "1" }));
    vi.advanceTimersByTime(FIRST_RUN_EXIT_COVER_MS - 1);
    await readAccounts(false);
    expect(providers.isFirstRunProviderPageUp()).toBe(true);

    vi.advanceTimersByTime(1);
    expect(providers.isFirstRunProviderPageUp()).toBe(false);
  });

  it("takes the step's end as final: a read sent before it ended does not put the page back up", async () => {
    await readAccounts(true);
    await readAccounts(false);

    await readAccounts(true);
    expect(providers.isFirstRunProviderStepPending()).toBe(false);
    expect(providers.isFirstRunProviderPageUp()).toBe(false);
  });

  it("takes another frame's word on the step's end as final too", async () => {
    await readAccounts(true);
    providers.followFirstRunProviderStepElsewhere();
    window.dispatchEvent(new StorageEvent("storage", { key: "first-run-provider-step-done", newValue: "1" }));

    await readAccounts(true);
    expect(providers.isFirstRunProviderPageUp()).toBe(false);
  });

  it("takes another frame's word on the step's end as final when it comes ahead of this page's first read of the accounts", async () => {
    providers.followFirstRunProviderStepElsewhere();
    window.dispatchEvent(new StorageEvent("storage", { key: "first-run-provider-step-done", newValue: "1" }));

    await readAccounts(true);
    expect(providers.isFirstRunProviderPageUp()).toBe(false);
  });

  it("takes the owner's leaving the page as final in the frame they left it in", async () => {
    await readAccounts(true);
    mockRequest.mockResolvedValueOnce({});
    await providers.finishFirstRunProviderStep("");

    await readAccounts(true);
    expect(providers.isFirstRunProviderStepPending()).toBe(false);
  });

  it("is up when a read finds the step owed after one that did not, as for a first run seeded after the page loaded", async () => {
    await readAccounts(false);

    await readAccounts(true);
    expect(providers.isFirstRunProviderPageUp()).toBe(true);
  });
});
