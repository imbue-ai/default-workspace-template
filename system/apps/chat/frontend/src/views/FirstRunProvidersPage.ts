/**
 * The first run's provider page: "Your cloud computer. Any AI, anytime."
 *
 * Imbue Studio's first run ends here, inside the new workspace: the shell covers the desktop with this
 * page until its owner connects an AI provider or skips. With nothing connected the lanes are tiles; a tile opens
 * that lane's sign-in in the provider chooser, which does the signing in. Once an account is connected the tiles
 * give way to a narrower list: one line per account, each confirmed "Connected", ending in an "Add another" row that
 * opens the chooser on its lanes. Skip goes with the first connection, and Next, which holds its place from the
 * start, comes in a beat after it so it follows the account's row (`.first-run-next-slot` in style.css). With two or
 * more connected the list marks the default, the account the first conversation and every new chat run on, and
 * every other row offers to make itself the default. Every row ends in Remove, which asks first; with the last
 * account gone the page is back where it started. Skip and Next both finish the step for good
 * (`finishFirstRunProviderStep`), after which the shell takes its cover down.
 *
 * The dialogs the page opens (the chooser, the removal's confirmation) fade the page into its own surface behind
 * them (`FIRST_RUN_DIALOG`), where a dialog elsewhere dims what is behind it.
 */

import m from "mithril";

import type { ShellConnection } from "@imbue/workspace-ui/src/app_contract";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { Lane, ProviderAccount } from "../models/Providers";
import {
  areLanesLoaded,
  closeProviderChooser,
  deleteAccount,
  finishFirstRunProviderStep,
  noteFirstRunProviderStepShown,
  getAccounts,
  getLanes,
  getSelectedAccount,
  isFirstRunProviderStepPending,
  isProviderChooserOpen,
  loadAccounts,
  loadLanesAndAccountsWithRetry,
  openProviderChooser,
  setDefaultAccount,
} from "../models/Providers";
import { reportProviderChooserOnScreenOnce } from "../shell";
import { buttonClass } from "@imbue/workspace-ui/src/components/Button";
import { cardClass } from "@imbue/workspace-ui/src/components/Card";
import { TOOLTIP_CLASS } from "@imbue/workspace-ui/src/components/hoverTooltip";
import { listRowClass } from "@imbue/workspace-ui/src/components/page";
import { MULTIPLE_SUBSCRIPTIONS_LINE, ProviderChooserModal, openSignInTab } from "./ProviderChooserModal";
import { providerMark } from "./providerMarks";
import { FIRST_RUN_DIALOG } from "./providerSignInStyles";
import { removeAccountDialog } from "./removeAccountDialog";

export const FIRST_RUN_PROVIDERS_TITLE = "Your cloud computer. Any AI, anytime.";
export const FIRST_RUN_PROVIDERS_LINE = "Studio runs your agents and apps 24/7. Connect your provider(s) to start.";
export const FIRST_RUN_CONNECTED_LABEL = "Connected";
export const FIRST_RUN_DEFAULT_TAG = "Default";
export const FIRST_RUN_MAKE_DEFAULT_LABEL = "Make default";
export const FIRST_RUN_REMOVE_LABEL = "Remove";
export const FIRST_RUN_ADD_ANOTHER_LABEL = "Add another";
export const FIRST_RUN_ADD_ANOTHER_LINE = "Seamlessly switch providers and plans";
export const FIRST_RUN_SKIP_LABEL = "Skip";
export const FIRST_RUN_NEXT_LABEL = "Next";
export const FIRST_RUN_FAILED_LINE = "That didn't go through. Try again.";

/** The class Next's slot wears while nothing is connected: there, but hidden and out of reach. */
export const NEXT_HELD_CLASS = "first-run-next-slot--held";
/** The card narrows to this once an account is connected; the title above it keeps the page's width. */
export const CONNECTED_CARD_CLASS = "max-w-[520px]";
/** On a phone, a row that also holds the default's control keeps its status's check and leaves the word to a screen
 *  reader, so the provider's name has the room. */
export const CROWDED_CONNECTED_WORD_CLASS = "max-phone:sr-only";

const ADD_ANOTHER_TIP_ID = "first-run-add-another-tip";

/** What each tile says under the provider's name: shorter than the chooser's own line, which has a row to itself. */
const TILE_LINE_BY_LANE: Readonly<Record<string, string>> = {
  anthropic: "Pro, Max or Ultra",
  openai: "ChatGPT plan",
  google: "Google account",
  grok: "Cursor sign-in",
  "opencode-go": "Open models",
  openrouter: "Many providers",
  "api-key": "Any provider",
};

// Provider artwork, outside the icon scale.
const MARK_SIZE = 22;

const ROW_PADDING_CLASS = "px-2.5 py-1";
/** A row's name and caption. The name takes its whole width before the caption gets any, so where the row is short
 *  of room the caption gives way first and the name is cut short only once the caption is gone. */
const ROW_WORDS_CLASS = "grid min-w-0 flex-1 grid-cols-[minmax(0,max-content)_minmax(0,1fr)] items-baseline gap-2";
const ROW_TITLE_CLASS = "truncate type-title";
const ROW_CAPTION_CLASS = "truncate type-caption text-content-subtle";
/** A lane tile: a card you press. */
const TILE_CLASS = cardClass({ interactive: true, extra: "first-run-tile flex items-center gap-2.5 px-3 py-2" });

/** Pin ``accountId`` as the default. A failure is reloaded over, so the tag never sits on an account the chat app
 *  does not hold as the default. */
function makeDefault(accountId: string): void {
  void setDefaultAccount(accountId, true)
    .catch((error: unknown) => {
      console.warn(`Could not make account ${accountId} the default`, error);
      void loadAccounts();
    })
    .finally(() => {
      m.redraw();
    });
}

export interface FirstRunProvidersPageAttrs {
  shell: ShellConnection;
  /** The client the shell framed the page for, "" when its URL named none. */
  clientId: string;
}

/** Tell the chrome the provider ask is on screen, once its tiles are drawn. */
function reportOnScreen(): void {
  if (areLanesLoaded()) reportProviderChooserOnScreenOnce(true);
}

export function FirstRunProvidersPage(): m.Component<FirstRunProvidersPageAttrs> {
  let isLeaving = false;
  /** Why the last thing asked of the page (leaving it, removing an account) did not happen. */
  let failure = "";
  /** The account whose removal is being confirmed. */
  let removalAccountId: string | null = null;

  function leave(shell: ShellConnection, clientId: string): void {
    if (isLeaving) return;
    isLeaving = true;
    failure = "";
    finishFirstRunProviderStep(clientId).then(
      () => {
        shell.firstRunProviderStep(false);
        m.redraw();
      },
      () => {
        isLeaving = false;
        failure = FIRST_RUN_FAILED_LINE;
        m.redraw();
      },
    );
  }

  /** Remove ``accountId``. A failure is reloaded over, and said only while the account is still listed: one that
   *  was already gone is removed all the same. */
  async function remove(accountId: string): Promise<void> {
    failure = "";
    try {
      await deleteAccount(accountId);
    } catch (error) {
      console.warn(`Could not remove account ${accountId}`, error);
      await loadAccounts().catch((reloadError: unknown) => {
        console.warn("Could not read the account list again", reloadError);
      });
      if (getAccounts().some((account) => account.id === accountId)) failure = FIRST_RUN_FAILED_LINE;
    } finally {
      m.redraw();
    }
  }

  function removeControl(account: ProviderAccount): m.Children {
    return m(
      "button",
      {
        type: "button",
        "data-first-run-remove": account.id,
        class: buttonClass("ghost", { sm: true, icon: true, extra: "first-run-remove" }),
        "aria-label": `${FIRST_RUN_REMOVE_LABEL} ${account.label}`,
        onclick: () => {
          removalAccountId = account.id;
        },
      },
      m.trust(icon("trash", { size: 16 })),
    );
  }

  function laneTile(lane: Lane): m.Children {
    return m(
      "button",
      {
        key: lane.id,
        type: "button",
        "data-first-run-lane": lane.id,
        class: TILE_CLASS,
        onclick: () => openProviderChooser({ laneId: lane.id, signInTab: openSignInTab(lane) }),
      },
      [
        m("span", { class: "first-run-mark", "aria-hidden": "true" }, m.trust(providerMark(lane.id, MARK_SIZE))),
        m("span", { class: "flex min-w-0 flex-1 flex-col text-left" }, [
          m("span", { class: ROW_TITLE_CLASS }, lane.provider_name),
          m("span", { class: ROW_CAPTION_CLASS }, TILE_LINE_BY_LANE[lane.id] ?? lane.subtitle),
        ]),
      ],
    );
  }

  /** What an account is to the default: nothing to say while it is the only one (``defaultAccountId`` null), else
   *  the tag on the default and, on any other, the button that makes it the default. */
  function defaultControl(account: ProviderAccount, defaultAccountId: string | null): m.Children {
    if (defaultAccountId === null) return null;
    if (account.id === defaultAccountId) {
      return m(
        "span",
        { "data-first-run-default": "", class: "px-2.5 type-caption whitespace-nowrap text-content-subtle" },
        FIRST_RUN_DEFAULT_TAG,
      );
    }
    return m(
      "button",
      {
        type: "button",
        "data-first-run-make-default": account.id,
        class: buttonClass("ghost", { sm: true, extra: "first-run-text-button" }),
        "aria-label": `${FIRST_RUN_MAKE_DEFAULT_LABEL}: ${account.label}`,
        onclick: () => makeDefault(account.id),
      },
      FIRST_RUN_MAKE_DEFAULT_LABEL,
    );
  }

  function accountRow(account: ProviderAccount, defaultAccountId: string | null): m.Children {
    return m(
      "div",
      { key: account.id, "data-first-run-account": account.id, class: `first-run-account-row ${ROW_PADDING_CLASS}` },
      [
        m("span", { class: "first-run-mark", "aria-hidden": "true" }, m.trust(providerMark(account.lane, MARK_SIZE))),
        m("span", { class: ROW_WORDS_CLASS }, [
          m("span", { class: ROW_TITLE_CLASS }, account.provider),
          m("span", { class: ROW_CAPTION_CLASS }, account.harness_label),
        ]),
        m(
          "span",
          {
            "data-first-run-connected": "",
            class: "first-run-connected flex items-center gap-1 type-caption whitespace-nowrap text-content-success",
          },
          [
            m.trust(icon("check", { size: 16 })),
            m(
              "span",
              { class: defaultAccountId === null ? "" : CROWDED_CONNECTED_WORD_CLASS },
              FIRST_RUN_CONNECTED_LABEL,
            ),
          ],
        ),
        defaultControl(account, defaultAccountId),
        removeControl(account),
      ],
    );
  }

  /** The list's last row: the chooser on its lanes, to connect one more, with a word on using several under the
   *  pointer or the keyboard's focus. Keyed, as the account rows beside it are. */
  function addAnotherRow(): m.Children {
    return m("div", { key: "add-another", class: "relative col-span-full" }, [
      m(
        "button",
        {
          type: "button",
          "data-first-run-add-another": "",
          class: listRowClass({
            extra: `first-run-add-another flex w-full items-center gap-3 text-left ${ROW_PADDING_CLASS}`,
          }),
          "aria-describedby": ADD_ANOTHER_TIP_ID,
          onclick: () => openProviderChooser(),
        },
        [
          m("span", { class: "first-run-mark", "aria-hidden": "true" }, m.trust(icon("plus", { size: 16 }))),
          m("span", { class: ROW_WORDS_CLASS }, [
            m("span", { class: ROW_TITLE_CLASS }, FIRST_RUN_ADD_ANOTHER_LABEL),
            m("span", { class: ROW_CAPTION_CLASS }, FIRST_RUN_ADD_ANOTHER_LINE),
          ]),
        ],
      ),
      m(
        "span",
        { id: ADD_ANOTHER_TIP_ID, role: "tooltip", class: `first-run-tip ${TOOLTIP_CLASS}` },
        MULTIPLE_SUBSCRIPTIONS_LINE,
      ),
    ]);
  }

  return {
    oninit(vnode) {
      void loadLanesAndAccountsWithRetry().then(() => m.redraw());
      noteFirstRunProviderStepShown(vnode.attrs.clientId).catch((error: unknown) => {
        console.warn("Could not note the first run's provider page shown", error);
      });
    },
    // The chrome keeps its cover over a new workspace until a provider ask is on screen: this page is that ask.
    oncreate: reportOnScreen,
    onupdate: reportOnScreen,
    view(vnode) {
      const { shell, clientId } = vnode.attrs;
      // Finished here or in another window: nothing is drawn while the shell takes its cover down.
      if (!isFirstRunProviderStepPending() && isLeaving) return m("div", { class: "first-run-page" });
      const accounts = getAccounts();
      const hasAccount = accounts.length > 0;
      const defaultAccountId = accounts.length > 1 ? (getSelectedAccount()?.id ?? null) : null;
      const removal = accounts.find((account) => account.id === removalAccountId) ?? null;
      return m("div", { id: "first-run-providers", class: "first-run-page" }, [
        m("div", { class: "my-auto flex w-full max-w-[640px] flex-col" }, [
          m("h1", { class: "first-run-headline text-center type-display text-balance" }, FIRST_RUN_PROVIDERS_TITLE),
          m("p", { class: "first-run-lead mt-3 text-center type-heading font-regular" }, FIRST_RUN_PROVIDERS_LINE),
          m(
            "div",
            {
              "data-first-run-card": "",
              class: `mx-auto mt-8 flex w-full flex-col py-4 ${hasAccount ? CONNECTED_CARD_CLASS : ""}`,
            },
            [
              hasAccount
                ? m(
                    "div",
                    { class: `first-run-list ${defaultAccountId === null ? "" : "first-run-list--with-default"}` },
                    [...accounts.map((account) => accountRow(account, defaultAccountId)), addAnotherRow()],
                  )
                : m("div", { class: "grid grid-cols-1 gap-2 sm:grid-cols-3" }, getLanes().map(laneTile)),
              failure === ""
                ? null
                : m("p", { class: "mt-6 text-center type-body text-content-danger", role: "alert" }, failure),
              // Sticky, so a long list never puts the way on out of reach. Skip is for leaving with nothing
              // connected; once something is, Next is the one way on.
              m(
                "div",
                {
                  class: "sticky bottom-0 -mb-4 mt-8 flex items-center justify-between gap-5 bg-surface py-4",
                },
                [
                  hasAccount
                    ? m("span")
                    : m(
                        "button",
                        {
                          id: "first-run-skip",
                          type: "button",
                          class: buttonClass("ghost", { extra: "first-run-skip" }),
                          disabled: isLeaving,
                          onclick: () => leave(shell, clientId),
                        },
                        FIRST_RUN_SKIP_LABEL,
                      ),
                  m(
                    "span",
                    {
                      "data-first-run-next-slot": "",
                      class: `first-run-next-slot ${hasAccount ? "" : NEXT_HELD_CLASS}`,
                    },
                    m(
                      "button",
                      {
                        id: "first-run-next",
                        type: "button",
                        class: buttonClass("primary", { extra: "first-run-next" }),
                        disabled: !hasAccount || isLeaving,
                        onclick: () => leave(shell, clientId),
                      },
                      FIRST_RUN_NEXT_LABEL,
                    ),
                  ),
                ],
              ),
            ],
          ),
        ]),
        isProviderChooserOpen()
          ? m(ProviderChooserModal, { onDismiss: closeProviderChooser, isFirstRun: true })
          : null,
        removal === null
          ? null
          : m(
              "div",
              { class: `${FIRST_RUN_DIALOG} contents` },
              removeAccountDialog(
                removal,
                () => {
                  removalAccountId = null;
                  void remove(removal.id);
                },
                () => {
                  removalAccountId = null;
                },
              ),
            ),
      ]);
    },
  };
}
