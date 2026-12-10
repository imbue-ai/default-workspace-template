/**
 * The color roles laid out as the spec's table does: each surface beside the content colors that go on it, grouped
 * by role, then the borders. Every role in ``tokens.css`` lands somewhere, so a new token shows up unedited: a new
 * ``surface-<role>``/``-bold`` pair forms its own group, and anything the rules don't place falls into the last one.
 */

import { roleName, sentenceCase, type DeclaredToken } from "./tokens";

/** One row: a surface (or, for colored text on the page, ``null``) and the content drawn on it; a border or a lone
 *  fill is a row with no content. */
export interface ColorPairRow {
  readonly kind: "surface" | "page" | "border" | "fill";
  readonly token: DeclaredToken | null;
  readonly contents: readonly DeclaredToken[];
}

export interface ColorPairGroup {
  readonly label: string;
  readonly rows: readonly ColorPairRow[];
}

/** What reads on each neutral surface, strongest first. */
const NEUTRAL_CONTENT: Readonly<Record<string, readonly string[]>> = {
  surface: ["content", "content-subtle", "content-subtlest"],
  "surface-raised": ["content", "content-subtle", "content-subtlest"],
  "surface-sunken": ["content", "content-subtle", "content-subtlest"],
  "surface-overlay": ["content", "content-subtle", "content-subtlest"],
  "surface-inverse": ["content-inverse", "content-inverse-subtle"],
  "surface-selected": ["content"],
};

export function colorPairGroups(colors: readonly DeclaredToken[]): readonly ColorPairGroup[] {
  const byRole = new Map(colors.map((color) => [roleName(color.name), color]));
  const placed = new Set<string>();
  const take = (role: string): DeclaredToken | null => {
    const token = byRole.get(role);
    if (token === undefined) return null;
    placed.add(role);
    return token;
  };
  const contentsOf = (roles: readonly string[]): DeclaredToken[] =>
    roles.flatMap((role) => {
      const token = take(role);
      return token === null ? [] : [token];
    });
  const surfaceRow = (role: string, contents: readonly string[]): ColorPairRow[] => {
    const token = take(role);
    return token === null ? [] : [{ kind: "surface", token, contents: contentsOf(contents) }];
  };

  const groups: ColorPairGroup[] = [];
  const neutral = Object.entries(NEUTRAL_CONTENT).flatMap(([role, contents]) => surfaceRow(role, contents));
  groups.push({ label: "Surfaces", rows: neutral });
  groups.push({ label: "Primary", rows: surfaceRow("surface-primary-bold", ["content-on-primary"]) });

  // Every role with a bold surface: its solid (inverse text), its pale tint (its own dark text), its text on the page.
  const statusRoles = Array.from(byRole.keys()).flatMap((role) => {
    const bold = /^surface-([a-z]+)-bold$/.exec(role);
    return bold !== null && bold[1] !== "primary" ? [bold[1]] : [];
  });
  for (const status of statusRoles) {
    const rows = [
      ...surfaceRow(`surface-${status}-bold`, ["content-inverse"]),
      ...surfaceRow(`surface-${status}`, [`content-on-${status}`]),
    ];
    const onPage = take(`content-${status}`);
    if (onPage !== null) rows.push({ kind: "page", token: null, contents: [onPage] });
    groups.push({ label: sentenceCase(status), rows });
  }
  groups.push({ label: "Neutral", rows: surfaceRow("surface-neutral", ["content-on-neutral"]) });

  const borders = colors.filter((color) => {
    const role = roleName(color.name);
    return (role === "border" || role.startsWith("border-")) && !placed.has(role);
  });
  for (const border of borders) placed.add(roleName(border.name));
  groups.push({
    label: "Borders",
    rows: borders.map((token) => ({ kind: "border", token, contents: [] })),
  });

  // Anything left: a surface the rules don't pair, the scrim. Content already placed stays where it is.
  const rest = colors.filter((color) => !placed.has(roleName(color.name)));
  if (rest.length > 0) {
    groups.push({ label: "Other", rows: rest.map((token) => ({ kind: "fill", token, contents: [] })) });
  }
  return groups.filter((group) => group.rows.length > 0);
}
