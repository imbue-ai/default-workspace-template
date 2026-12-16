import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it, vi } from "vitest";
import type { HarnessCatalog } from "./HarnessCatalog";

/** The model-naming cases the backend's tests run too (``usage_breakdown.py``), so the two stay identical. */
const MODEL_LABEL_CASES = JSON.parse(
  readFileSync(join(__dirname, "../../../../../testdata/model_labels/cases.json"), "utf8"),
) as { catalog: Record<string, string>; label_cases: { id: string; label: string | null }[] };

const { mockRequest } = vi.hoisted(() => ({ mockRequest: vi.fn() }));
vi.mock("mithril", () => ({ default: { request: mockRequest, redraw: vi.fn() } }));
vi.mock("@imbue/workspace-ui/src/base-path", () => ({ apiUrl: (path: string) => path }));

// The catalog cache and the single-flight promise are module-level state, so
// each test gets a fresh copy of the module.
async function loadHarnessCatalog(): Promise<typeof import("./HarnessCatalog")> {
  vi.resetModules();
  mockRequest.mockReset();
  return import("./HarnessCatalog");
}

function catalogFixture(popups: HarnessCatalog["popups"]): HarnessCatalog {
  return {
    label: "Codex",
    options: [],
    switch_mode: "on_change",
    picker_mode: "dynamic",
    native_atomic_shoulder_tap_possible: true,
    supports_compaction: true,
    can_interrupt_compaction: true,
    popups,
  };
}

const CATALOGS = {
  claude: catalogFixture([
    { trigger: "composer_command", commands: ["/login", "/logout"], action: "open_auth" },
    { trigger: "composer_command", commands: ["/status", "/exit"], action: "notice" },
    { trigger: "turn_check", commands: [], action: "fast_mode_limit", notice_body: "Billed through the API." },
  ]),
  codex: catalogFixture([{ trigger: "turn_check", commands: [], action: "fast_mode_limit" }]),
  "pi-coding": catalogFixture([{ trigger: "composer_command", commands: ["/login"], action: "open_auth" }]),
};

describe("findComposerPopup", () => {
  async function loaded(): Promise<typeof import("./HarnessCatalog")> {
    const harnessCatalog = await loadHarnessCatalog();
    mockRequest.mockResolvedValue(CATALOGS);
    await harnessCatalog.ensureHarnessCatalogs();
    return harnessCatalog;
  }

  it("matches on the first token, so every argument form matches too", async () => {
    const harnessCatalog = await loaded();
    expect(harnessCatalog.findComposerPopup("claude", "/status")?.command).toBe("/status");
    expect(harnessCatalog.findComposerPopup("claude", "/status extra words")?.command).toBe("/status");
    expect(harnessCatalog.findComposerPopup("claude", "/login please")?.popup.action).toBe("open_auth");
  });

  it("ignores case and surrounding whitespace", async () => {
    const harnessCatalog = await loaded();
    expect(harnessCatalog.findComposerPopup("claude", "  /STATUS  ")?.command).toBe("/status");
  });

  it("leaves a command mentioned mid-sentence alone", async () => {
    const harnessCatalog = await loaded();
    expect(harnessCatalog.findComposerPopup("claude", "please run /status for me")).toBeNull();
    expect(harnessCatalog.findComposerPopup("claude", "hello there")).toBeNull();
  });

  it("matches only what the agent's own harness declared", async () => {
    const harnessCatalog = await loaded();
    expect(harnessCatalog.findComposerPopup("pi-coding", "/status")).toBeNull();
    expect(harnessCatalog.findComposerPopup("pi-coding", "/login")?.popup.action).toBe("open_auth");
    expect(harnessCatalog.findComposerPopup(undefined, "/status")).toBeNull();
  });
});

describe("hasFastModeLimit", () => {
  it("reports the harness's turn_check declaration", async () => {
    const harnessCatalog = await loadHarnessCatalog();
    mockRequest.mockResolvedValue(CATALOGS);
    await harnessCatalog.ensureHarnessCatalogs();
    expect(harnessCatalog.hasFastModeLimit("claude")).toBe(true);
    expect(harnessCatalog.hasFastModeLimit("pi-coding")).toBe(false);
    expect(harnessCatalog.hasFastModeLimit(undefined)).toBe(false);
  });
});

describe("getFastModeLimitNoticeBody", () => {
  it("is the line the turn_check popup declared, and null where it declared none", async () => {
    const harnessCatalog = await loadHarnessCatalog();
    mockRequest.mockResolvedValue(CATALOGS);
    await harnessCatalog.ensureHarnessCatalogs();
    expect(harnessCatalog.getFastModeLimitNoticeBody("claude")).toBe("Billed through the API.");
    expect(harnessCatalog.getFastModeLimitNoticeBody("codex")).toBeNull();
    expect(harnessCatalog.getFastModeLimitNoticeBody("pi-coding")).toBeNull();
    expect(harnessCatalog.getFastModeLimitNoticeBody(undefined)).toBeNull();
  });
});

describe("findModelLabel", () => {
  const option = (id: string, label: string, reported: string | null = null): HarnessCatalog["options"][number] => ({
    id,
    label,
    efforts: [],
    default_effort: null,
    supports_fast: false,
    in_picker: true,
    harness_reported_model_id: reported,
  });

  async function loaded(): Promise<typeof import("./HarnessCatalog")> {
    const harnessCatalog = await loadHarnessCatalog();
    mockRequest.mockResolvedValue({
      claude: {
        ...catalogFixture([]),
        options: [option("opus", "Opus 5.5", "claude-opus-4-8"), option("sonnet", "Sonnet 5.5", "claude-sonnet-5")],
      },
      codex: {
        ...catalogFixture([]),
        options: [option("gpt-5", "GPT-5"), option("gpt-5-codex", "GPT-5 Codex"), option("opus", "Codex's opus")],
      },
    });
    await harnessCatalog.ensureHarnessCatalogs();
    return harnessCatalog;
  }

  it("names an exact id, and the same model with only a date or an alias after its id", async () => {
    const { findModelLabel } = await loaded();
    expect(findModelLabel("claude-opus-4-8")).toBe("Opus 5.5");
    expect(findModelLabel("claude-opus-4-8-20251101")).toBe("Opus 5.5");
    expect(findModelLabel("claude-sonnet-5@20250514")).toBe("Sonnet 5.5");
    expect(findModelLabel("gpt-5-codex-latest")).toBe("GPT-5 Codex");
    expect(findModelLabel("gpt-5-2025-08-07")).toBe("GPT-5");
  });

  it("does not take a model for another that merely starts with its id", async () => {
    const { findModelLabel } = await loaded();
    expect(findModelLabel("gpt-5.1")).toBeNull();
    expect(findModelLabel("gpt-50")).toBeNull();
    expect(findModelLabel("claude-opus-4-80")).toBeNull();
    expect(findModelLabel("gemini-4")).toBeNull();
    // A smaller model of the same line is another model, not a variant of the one the catalog lists.
    expect(findModelLabel("gpt-5-codex-mini")).toBeNull();
    expect(findModelLabel("gpt-5-mini")).toBeNull();
    // A date needs its separator: digits run straight on are another version.
    expect(findModelLabel("claude-sonnet-520250514")).toBeNull();
  });

  it("names every shared case as the backend does, against the shared catalog", async () => {
    const harnessCatalog = await loadHarnessCatalog();
    mockRequest.mockResolvedValue({
      shared: {
        ...catalogFixture([]),
        options: Object.entries(MODEL_LABEL_CASES.catalog).map(([id, label]) => option(id, label)),
      },
    });
    await harnessCatalog.ensureHarnessCatalogs();
    const named = MODEL_LABEL_CASES.label_cases.map(({ id }) => ({ id, label: harnessCatalog.findModelLabel(id) }));
    expect(named).toEqual(MODEL_LABEL_CASES.label_cases);
    expect(named.length).toBeGreaterThan(0);
  });

  it("prefers the catalog of the harness the reply came from", async () => {
    const { findModelLabel } = await loaded();
    expect(findModelLabel("opus", "codex")).toBe("Codex's opus");
    expect(findModelLabel("opus", "claude")).toBe("Opus 5.5");
    // Its own catalog does not know it: any other catalog's name is still better than none.
    expect(findModelLabel("gpt-5", "claude")).toBe("GPT-5");
  });
});

describe("ensureHarnessCatalogs", () => {
  it("is single-flight: concurrent awaiters share one request", async () => {
    const harnessCatalog = await loadHarnessCatalog();
    mockRequest.mockResolvedValue(CATALOGS);
    await Promise.all([harnessCatalog.ensureHarnessCatalogs(), harnessCatalog.ensureHarnessCatalogs()]);
    expect(mockRequest).toHaveBeenCalledTimes(1);
    expect(harnessCatalog.getHarnessCatalog("claude")).not.toBeNull();
  });

  it("retries after a failed load rather than wedging the session", async () => {
    // The composer's slash-command guard awaits this before deciding; a fetch
    // failure must not disable the guard until the next page load.
    const harnessCatalog = await loadHarnessCatalog();
    vi.spyOn(console, "warn").mockImplementation(() => {});
    mockRequest.mockRejectedValueOnce(new Error("offline"));
    await harnessCatalog.ensureHarnessCatalogs();
    expect(harnessCatalog.getHarnessCatalog("claude")).toBeNull();

    mockRequest.mockResolvedValue(CATALOGS);
    await harnessCatalog.ensureHarnessCatalogs();
    expect(harnessCatalog.getHarnessCatalog("claude")).not.toBeNull();
  });
});
