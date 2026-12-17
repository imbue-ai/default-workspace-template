/**
 * The design system's tokens, read out of the shared library's ``tokens.css`` rather than listed here, so a token
 * added there appears in the catalog with no edit to this app.
 *
 * ``tokens.css`` declares every value once on ``:root``, in sections opened by a ``/* ---- Name ...`` comment:
 *   - the colour keys (``--color-key-*``), which the workspace colour sets;
 *   - the colour families, twelve steps each (``--color-neutral-1`` ... ``--color-danger-12``);
 *   - the colour roles, between the "---- Colour tokens" and "---- States" markers, which views use, each named by
 *     the layer it paints first (``--color-surface-*``, ``--color-content-*``, ``--color-border-*``);
 *   - the computed states (``--_state-hover-*``, ``--_state-pressed-*``);
 *   - the scales: type, spacing, sizes, shape, elevation, focus, the opacities, motion and layers.
 * This module reads those sections.
 */

/** One custom property as declared: its name without the leading ``--`` (``color-surface``, ``radius-lg``), its value
 *  as written, and the comment that
 *  says what it is for (the one on the line before it, or after it on its own line), or "". */
export interface DeclaredToken {
  readonly name: string;
  readonly value: string;
  readonly note: string;
}

/** The colour roles of one layer ("Surface", "Content", "Border"), in declaration order. */
export interface ColorGroup {
  readonly label: string;
  readonly colors: readonly DeclaredToken[];
}

/** One colour family (``neutral``): its twelve steps, lightest first. */
export interface ColorFamily {
  readonly name: string;
  readonly steps: readonly DeclaredToken[];
}

/** One computed state of one family: ``--_state-hover-primary`` is ``{ family: "primary", state: "hover" }``. */
export interface StateToken extends DeclaredToken {
  readonly family: string;
  readonly state: string;
}

/** One ``---- Name`` section of the scales, by the words that open its marker ("Sizes", "Motion"). */
export interface TokenSection {
  readonly label: string;
  readonly tokens: readonly DeclaredToken[];
}

export interface DesignTokens {
  /** The keys the workspace colour sets, with their chroma, hue and lightness numbers. */
  readonly keys: readonly DeclaredToken[];
  readonly families: readonly ColorFamily[];
  /** The colour roles a view uses (``bg-surface-primary-bold``), grouped by the layer they paint. */
  readonly colorGroups: readonly ColorGroup[];
  /** The computed hover and pressed states, per family. */
  readonly states: readonly StateToken[];
  /** Every other section: type, spacing, sizes, shape, elevation, focus, states, motion, layers. */
  readonly sections: readonly TokenSection[];
}

const SECTION_MARKER = /^-{4}\s*/;
const COLOR_ROLES_MARKER = "Colour tokens";
const STATES_MARKER = "States";
const COLOR_PREFIX = "color-";
const KEY_PREFIX = "color-key-";
const FAMILY_STEP = /^color-([a-z]+)-(\d+)$/;
const STATE_NAME = /^_state-([a-z]+)-([a-z]+)$/;

/** The text between the braces of the first block whose header matches ``header``, or "" when there is none. */
export function blockBody(css: string, header: RegExp): string {
  const match = header.exec(css);
  if (match === null) return "";
  const open = css.indexOf("{", match.index + match[0].length - 1);
  let depth = 0;
  for (let index = open; index < css.length; index += 1) {
    if (css[index] === "{") depth += 1;
    if (css[index] === "}") {
      depth -= 1;
      if (depth === 0) return css.slice(open + 1, index);
    }
  }
  return css.slice(open + 1);
}

type Entry = { readonly kind: "section"; readonly label: string } | ({ readonly kind: "token" } & DeclaredToken);

const COMMENT_OR_DECLARATION = /\/\*([\s\S]*?)\*\/|--([\w-]+)\s*:\s*([^;]+);/g;

function squash(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

/** A section marker's label: its words up to the first ":", "(", "," or "." ("Colour keys (set by ...)" reads
 *  "Colour keys"), with the run of dashes that closes the marker dropped. */
function sectionLabel(comment: string): string {
  const words = comment.replace(SECTION_MARKER, "").replace(/-{3,}.*$/, "");
  return squash(words.split(/[:(,.]/)[0]);
}

/** A block's section markers and declarations, in source order, each declaration with its note. A comment on a line
 *  of its own is the note of the declaration after it; one after a declaration on the same line is that one's, in
 *  place of any comment above it. */
function entries(body: string): Entry[] {
  const result: Entry[] = [];
  let pendingNote = "";
  let lastEnd = 0;
  for (const match of body.matchAll(COMMENT_OR_DECLARATION)) {
    const between = body.slice(lastEnd, match.index);
    lastEnd = match.index + match[0].length;
    if (match[1] !== undefined) {
      const text = squash(match[1]);
      if (SECTION_MARKER.test(text)) {
        result.push({ kind: "section", label: sectionLabel(text) });
        pendingNote = "";
        continue;
      }
      const previous = result[result.length - 1];
      if (!between.includes("\n") && previous?.kind === "token") {
        result[result.length - 1] = { ...previous, note: text };
      } else {
        pendingNote = text;
      }
      continue;
    }
    result.push({ kind: "token", name: match[2], value: squash(match[3]), note: pendingNote });
    pendingNote = "";
  }
  return result;
}

/** A colour role's name without the ``color-`` prefix: the name its utilities carry (``surface-primary-bold`` in
 *  ``bg-surface-primary-bold``). */
export function roleName(name: string): string {
  return name.startsWith(COLOR_PREFIX) ? name.slice(COLOR_PREFIX.length) : name;
}

/** A colour role's layer: the first word after ``color-`` (``color-surface-danger`` is "surface",
 *  ``color-content-on-danger`` is "content"). */
function layerOf(name: string): string {
  return roleName(name).split("-")[0];
}

export function sentenceCase(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function readDesignTokens(css: string): DesignTokens {
  const keys: DeclaredToken[] = [];
  const families = new Map<string, DeclaredToken[]>();
  const colorGroups: { label: string; colors: DeclaredToken[] }[] = [];
  const states: StateToken[] = [];
  const sections: { label: string; tokens: DeclaredToken[] }[] = [];
  let section = "";
  let isInRoles = false;

  for (const entry of entries(blockBody(css, /:root\s*\{/))) {
    if (entry.kind === "section") {
      section = entry.label;
      if (section.startsWith(COLOR_ROLES_MARKER)) isInRoles = true;
      else if (section.startsWith(STATES_MARKER)) isInRoles = false;
      continue;
    }
    const token: DeclaredToken = { name: entry.name, value: entry.value, note: entry.note };
    const state = STATE_NAME.exec(token.name);
    if (state !== null) {
      states.push({ ...token, state: state[1], family: state[2] });
      continue;
    }
    // A name that starts with "_" is a step of a recipe (the primary's text before its tint), not a token to use.
    if (token.name.startsWith("_")) continue;
    if (token.name.startsWith(KEY_PREFIX)) {
      keys.push(token);
      continue;
    }
    if (isInRoles) {
      const label = sentenceCase(layerOf(token.name));
      const last = colorGroups[colorGroups.length - 1];
      if (last?.label === label) last.colors.push(token);
      else colorGroups.push({ label, colors: [token] });
      continue;
    }
    const step = FAMILY_STEP.exec(token.name);
    if (step !== null && section.startsWith("Colour")) {
      const steps = families.get(step[1]) ?? [];
      steps.push(token);
      families.set(step[1], steps);
      continue;
    }
    const last = sections[sections.length - 1];
    if (last?.label === section) last.tokens.push(token);
    else sections.push({ label: section, tokens: [token] });
  }

  return {
    keys,
    families: Array.from(families, ([name, steps]) => ({ name, steps })),
    colorGroups,
    states,
    sections,
  };
}

/** The tokens whose name starts with ``prefix`` (``"radius-"``), in declaration order. */
export function tokensWithPrefix(tokens: readonly DeclaredToken[], prefix: string): DeclaredToken[] {
  return tokens.filter((token) => token.name.startsWith(prefix));
}

/** The tokens of the sections labelled ``label`` ("Sizes", "Type roles"), in declaration order. */
export function sectionTokens(tokens: DesignTokens, label: string): readonly DeclaredToken[] {
  return tokens.sections.filter((section) => section.label === label).flatMap((section) => section.tokens);
}

/** Every scale token in one list, for a lookup by name. */
export function allScaleTokens(tokens: DesignTokens): readonly DeclaredToken[] {
  return tokens.sections.flatMap((section) => section.tokens);
}
