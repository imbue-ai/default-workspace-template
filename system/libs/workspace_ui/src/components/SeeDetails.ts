import m from "mithril";

import { disclosureChevron } from "./disclosure";

/**
 * The collapsed "See details" under a failure's sentence: everything underneath it (a status, the server's own text,
 * command output), kept for a technical reader and a bug report rather than put on the visible line. A disclosure:
 * a quiet caption trigger with its chevron, and the text in literal type under it. Renders nothing when there is
 * nothing to show. Keep every utility name a contiguous literal.
 */
export interface SeeDetailsAttrs {
  readonly details: string | null;
  /** The reader opened the details. */
  readonly onOpen?: () => void;
  /** Drawn on the inverse surface (a toast): the inverse content colours, and no sunken fill under the text. */
  readonly onInverse?: boolean;
}

// Inline, so the trigger sits where its container aligns text (centred in a centred failure state) and stays there
// when the details open and widen the disclosure.
const TRIGGER_CLASS =
  "see-details-toggle inline-flex cursor-pointer list-none items-center gap-1 rounded-sm type-caption select-none " +
  "transition-colors duration-base ease-out focus-ring-gap";
const TRIGGER_ON_PAGE = "text-content-subtlest hover:text-content-subtle active:text-content";
const TRIGGER_ON_INVERSE =
  "[--focus-color:var(--color-content-inverse)] text-content-inverse-subtle hover:text-content-inverse";

const TEXT_CLASS =
  "see-details-text mt-1 max-h-[30vh] overflow-auto text-left type-literal whitespace-pre-wrap wrap-anywhere select-text";
const TEXT_ON_PAGE = "rounded-md bg-surface-sunken p-2 text-content-subtle";
const TEXT_ON_INVERSE = "text-content-inverse-subtle";

export const SeeDetails: m.Component<SeeDetailsAttrs> = {
  view(vnode) {
    const { details, onOpen, onInverse = false } = vnode.attrs;
    if (details === null || details.trim() === "") return null;
    const ontoggle = (event: Event): void => {
      if ((event.currentTarget as HTMLDetailsElement).open) onOpen?.();
    };
    return m("details", { class: "see-details max-w-full type-caption", ontoggle }, [
      m("summary", { class: `${TRIGGER_CLASS} ${onInverse ? TRIGGER_ON_INVERSE : TRIGGER_ON_PAGE}` }, [
        disclosureChevron("auto", { size: 12 }),
        "See details",
      ]),
      m("pre", { class: `${TEXT_CLASS} ${onInverse ? TEXT_ON_INVERSE : TEXT_ON_PAGE}` }, details),
    ]);
  },
};
