/**
 * The row of service logos on the tour's card about connecting data: each logo in a small tile of its own, the row
 * sliding by on a loop where motion is welcome, its ends fading out. The row is drawn twice, back to back, and slid
 * by one copy's width, so the loop has no seam (the stylesheet's ``.tour-logos``).
 *
 * The artwork is Imbue Studio's own service-icon set, fetched at build time from the mngr commit pyproject.toml pins
 * (system/scripts/fetch_mngr_assets.sh, run by the npm workspace root's prebuild), as the chat's permission cards
 * take theirs (the chat's ``views/service-marks.ts``).
 */

import m from "mithril";

/** The services shown, in order, by the name their artwork is filed under. */
const LOGO_SERVICES: readonly string[] = [
  "google-gmail",
  "slack",
  "google-drive",
  "notion-mcp",
  "dropbox",
  "figma",
  "linear",
  "google-docs",
  "zoom",
  "google-sheets",
  "discord",
  "stripe",
  "todoist",
  "calendly",
];

// ``no-inline`` keeps each logo an emitted file rather than a data URI folded into the shell's bundle, which every
// load of the desktop would carry for a card most loads never show.
const LOGO_MODULES = import.meta.glob<string>(
  "../../../../../vendor/mngr-assets/apps/minds/imbue/minds/desktop_client/static/service_icons/{google-gmail,slack,google-drive,notion-mcp,dropbox,figma,linear,google-docs,zoom,google-sheets,discord,stripe,todoist,calendly}.svg",
  { eager: true, query: "?url&no-inline", import: "default" },
);

const LOGO_URL_BY_SERVICE: Readonly<Record<string, string>> = Object.fromEntries(
  Object.entries(LOGO_MODULES).map(([filePath, url]): [string, string] => [
    filePath.slice(filePath.lastIndexOf("/") + 1, -".svg".length),
    url,
  ]),
);

/** The logos the build found, in the order they are shown. Fewer than ``LOGO_SERVICES`` means the artwork moved,
 *  which would otherwise show only as a shorter row. */
export const TOUR_LOGO_URLS: readonly string[] = LOGO_SERVICES.map((service) => LOGO_URL_BY_SERVICE[service]).filter(
  (url): url is string => url !== undefined,
);
export const TOUR_LOGO_SERVICE_COUNT = LOGO_SERVICES.length;

const LOGOS_LABEL =
  "Logos of services a workspace can connect to: Gmail, Slack, Google Drive, Notion, Dropbox, Figma, and more";

function logoRow(): m.Children {
  return m(
    "div",
    { class: "flex shrink-0 gap-1.5 pr-1.5" },
    TOUR_LOGO_URLS.map((url) =>
      m(
        "span",
        { class: "flex size-7 shrink-0 items-center justify-center rounded-md bg-surface-raised shadow-raised" },
        m("img", { src: url, alt: "", class: "size-4 object-contain", draggable: false }),
      ),
    ),
  );
}

/** The strip, or nothing when the build found no artwork. */
export function tourLogoStrip(): m.Children {
  if (TOUR_LOGO_URLS.length === 0) return null;
  return m(
    "div",
    { role: "img", "aria-label": LOGOS_LABEL, "data-tour-logos": "", class: "tour-logos mt-3 overflow-hidden py-0.5" },
    m("div", { class: "tour-logos-track flex w-max" }, [logoRow(), logoRow()]),
  );
}
