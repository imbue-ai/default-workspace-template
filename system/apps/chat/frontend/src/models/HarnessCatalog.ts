/**
 * The static, per-harness model catalog -- the model bar's compile-time half.
 *
 * Fetched once from `GET /api/harnesses` and cached by harness. Holds everything
 * the bar needs that does not vary per chat: the selectable models (and which
 * efforts each declares, which are shown) and the switch mode. The per-chat live
 * selection arrives separately, on the chats WebSocket as each chat's active agent's
 * `model_choice` (see Chats.ts). The backend already computes which catalog
 * option a live choice matched, so the frontend never re-matches. The provider a chat runs on
 * is not here either -- the combo card reads it from the chat's own account label.
 */

import m from "mithril";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";

export interface EffortChoice {
  level: string;
  in_picker: boolean;
}

export interface CatalogModelOption {
  id: string;
  label: string;
  efforts: EffortChoice[];
  // The effort the model runs at when none has been picked (codex), or null when the harness does
  // not report one. A live choice whose effort is null is running at this level.
  default_effort: string | null;
  supports_fast: boolean;
  in_picker: boolean;
  // The raw model id the harness reports in its live state file (or null = same as `id`).
  // Matched on the backend; the frontend reconciles against the matched option, not this.
  harness_reported_model_id: string | null;
}

/** The effort an agent is running at: the one it recorded, else its model's default. A harness that
 *  records no effort until one is picked (codex) runs at the default meanwhile. */
export function effortInEffect(recordedEffort: string | null, option: CatalogModelOption | null): string | null {
  return recordedEffort ?? option?.default_effort ?? null;
}

/** The effort a newly chosen model starts at: its default when it offers that level, else its first
 *  shown (or first declared) effort. Null when the model has no effort axis. */
export function startingEffort(option: CatalogModelOption): string | null {
  if (option.default_effort !== null && option.efforts.some((effort) => effort.level === option.default_effort)) {
    return option.default_effort;
  }
  const shown = option.efforts.filter((effort) => effort.in_picker);
  return (shown[0] ?? option.efforts[0])?.level ?? null;
}

// A popup the harness declared for the chat UI (see HarnessSpec.popups on the
// backend). `composer_command` popups match a typed message's first token against
// `commands` at send time; the `turn_check` popup is the fast-mode turn-limit
// check ChatPanel runs per render. The frontend acts on whatever the agent's
// harness declared -- it never branches on the harness name.
export interface HarnessPopup {
  trigger: "composer_command" | "turn_check";
  commands: string[];
  action: "notice" | "open_auth" | "fast_mode_limit";
  /** `notice`: replaces the notice's default body. Absent for most declines, which are
   *  declined for the same reason (the command takes over the terminal); present where
   *  the harness has a more specific thing to say. `fast_mode_limit`: a line the
   *  turn-limit notice adds after its default body. */
  notice_body?: string | null;
}

export interface HarnessCatalog {
  // The harness's user-facing name ("Claude Code"), from the backend's one table of them.
  label: string;
  // The static catalog options. A "dynamic" picker's rows are per agent, fetched from /model-options on
  // open: codex and antigravity carry none here, and grok the models its pinned binary embeds.
  options: CatalogModelOption[];
  // "eager_then_reconcile" (optimistic) | "on_change" (no overlay)
  switch_mode: string;
  picker_mode: string; // "list" | "search" | "dynamic" -- how the model dropdown sources/renders options
  // Whether the "Shoulder tap" button can flush the queue atomically (merge into the live
  // turn without a restart). Every current harness supports it (claude via its cancel chord,
  // pi via its inbox sentinel, codex via its live ledger); a false harness would fall back
  // to the restart-based flush.
  native_atomic_shoulder_tap_possible: boolean;
  // Whether the chat's idle sweep can compact this harness's agents.
  supports_compaction: boolean;
  // Whether the stop button's interrupt cancels a compaction in progress; where it does not, the
  // button is hidden while the agent is compacting.
  can_interrupt_compaction: boolean;
  // The harness's declared popups plus its agent-auth surface, merged into the
  // payload from the backend HarnessSpec.
  popups: HarnessPopup[];
}

const catalogByHarness = new Map<string, HarnessCatalog>();
// Single-flight load: the in-flight (or completed) fetch, or null before the first
// attempt and after a failure -- so callers can genuinely await the load and a
// failed fetch is retried by the next caller rather than wedging the session.
let loadPromise: Promise<void> | null = null;

/** The catalog for a harness, or null when unknown / not yet loaded. */
export function getHarnessCatalog(harness: string | undefined): HarnessCatalog | null {
  if (!harness) {
    return null;
  }
  return catalogByHarness.get(harness) ?? null;
}

/** What may follow a catalog id on the same model: only a date stamp ("-20250514", "@20250514", "-2024-08-06") or
 *  an alias ("-latest"). Anything else ("-mini", "-1", ".1") names another model. The backend's
 *  ``_is_variant_of`` (``usage_breakdown.py``) follows the same rule; both run the cases in
 *  ``system/testdata/model_labels/cases.json``. */
const MODEL_VARIANT_SUFFIX = /^(?:[-@]\d{8}|-\d{4}-\d{2}-\d{2}|-latest)$/;

/** Whether `modelId` is the model `key` names, with only a date or an alias after it. "gpt-5-mini" and "gpt-5.1" are
 *  not "gpt-5". */
function isVariantOf(modelId: string, key: string): boolean {
  if (key === "" || modelId.length <= key.length || !modelId.startsWith(key)) return false;
  return MODEL_VARIANT_SUFFIX.test(modelId.slice(key.length));
}

/** The label of `modelId` in `options`: the option whose id (or the id its harness reports) is `modelId` exactly,
 *  else the one with the longest id `modelId` is a dated or aliased variant of. */
function labelIn(options: readonly CatalogModelOption[], modelId: string): string | null {
  const keysOf = (option: CatalogModelOption): string[] =>
    option.harness_reported_model_id === null ? [option.id] : [option.harness_reported_model_id, option.id];
  const exact = options.find((option) => keysOf(option).includes(modelId));
  if (exact !== undefined) return exact.label;
  let best: { label: string; length: number } | null = null;
  for (const option of options) {
    for (const key of keysOf(option)) {
      if (isVariantOf(modelId, key) && (best === null || key.length > best.length)) {
        best = { label: option.label, length: key.length };
      }
    }
  }
  return best?.label ?? null;
}

/** The display label of a model id a transcript reports: from `harness`'s own catalog first (the harness the reply
 *  came from, when known), then from whichever other loaded catalog knows it. Null when none does. */
export function findModelLabel(modelId: string, harness: string | null = null): string | null {
  const own = harness === null ? null : getHarnessCatalog(harness);
  const ownLabel = own === null ? null : labelIn(own.options, modelId);
  if (ownLabel !== null) return ownLabel;
  const others = [...catalogByHarness.entries()]
    .filter(([name]) => name !== harness)
    .flatMap(([, catalog]) => catalog.options);
  return labelIn(others, modelId);
}

/** Load the catalogs once (single-flight). Awaiting this while a load is in
 *  flight resolves when THAT load lands, so a caller that needs the data (the
 *  composer's slash-command guard) can block on it. Safe to call on every
 *  agent switch. */
export function ensureHarnessCatalogs(): Promise<void> {
  if (loadPromise === null) {
    loadPromise = m
      .request<Record<string, HarnessCatalog>>({
        method: "GET",
        url: apiUrl("/api/harnesses"),
      })
      .then((data) => {
        for (const [harness, catalog] of Object.entries(data)) {
          catalogByHarness.set(harness, catalog);
        }
        m.redraw();
      })
      .catch((error) => {
        console.warn("Failed to load harness catalogs", error);
        loadPromise = null;
      });
  }
  return loadPromise;
}

/** The composer_command popup of `harness` matching `text`'s first token, or null.
 *  Matched on the command name (first whitespace token, lowercased, exact), so
 *  every argument form matches with its command -- deliberately over-matching,
 *  because a declined form that would have worked costs one trip to the terminal
 *  while an allowed one can take over the agent's pane or run the wrong auth flow. */
export function findComposerPopup(
  harness: string | undefined,
  text: string,
): { popup: HarnessPopup; command: string } | null {
  const firstToken = text.trim().toLowerCase().split(/\s+/, 1)[0] ?? "";
  if (!firstToken.startsWith("/")) {
    return null;
  }
  for (const popup of getHarnessCatalog(harness)?.popups ?? []) {
    if (popup.trigger === "composer_command" && popup.commands.includes(firstToken)) {
      return { popup, command: firstToken };
    }
  }
  return null;
}

function findFastModeLimitPopup(harness: string | undefined): HarnessPopup | undefined {
  return (getHarnessCatalog(harness)?.popups ?? []).find(
    (popup) => popup.trigger === "turn_check" && popup.action === "fast_mode_limit",
  );
}

/** Whether `harness` declared the fast-mode turn limit: it can launch fast, and the limit applies. */
export function hasFastModeLimit(harness: string | undefined): boolean {
  return findFastModeLimitPopup(harness) !== undefined;
}

/** The line `harness` declared for the fast-mode turn-limit notice to add after its default
 *  body, or null when it declared none (or no turn limit at all). */
export function getFastModeLimitNoticeBody(harness: string | undefined): string | null {
  return findFastModeLimitPopup(harness)?.notice_body ?? null;
}
