/**
 * The phone's start sheet (plan-phone-interface.md): the launcher's menu made tappable. The field takes the
 * launcher's placeholder and is not focused on open (a keyboard rising over the rows would hide them); its rows
 * are the launcher's own, from ``reducers/launcherRows``, with the free-text rows tapped rather than chorded.
 * Enter runs the highlighted row, as the launcher's field does.
 */

import m from "mithril";
import type { FailureNotice } from "../../model/failures";
import { BARE_INPUT_CLASS, fieldShellClass } from "@imbue/workspace-ui/src/components/Input";
import { MODAL_TITLE_CLASS } from "@imbue/workspace-ui/src/components/Modal";
import type { LauncherMenuRows, LauncherRow } from "../../reducers/launcherRows";
import { LAUNCHER_PLACEHOLDER, isLineBreakChord } from "../LauncherField";
import type { ReportBug } from "../FailureLine";
import { LauncherSections, launcherFailureLine } from "../LauncherMenu";
import { Sheet } from "./Sheet";

export const START_SHEET_TITLE = "Open something";

export interface StartSheetAttrs {
  readonly menu: LauncherMenuRows;
  readonly highlightIndex: number;
  readonly query: string;
  readonly onQuery: (query: string) => void;
  readonly onRun: (row: LauncherRow) => void;
  readonly onHighlight: (index: number) => void;
  readonly onRunHighlight: () => void;
  readonly onDismiss: () => void;
  /** Why the last row the sheet ran failed, shown under its field, which still holds its text. */
  readonly failure: FailureNotice | null;
  /** Report a bug about that failure where it offers one; null where no bug report can be opened. */
  readonly onReportBug: ReportBug;
}

export const StartSheet: m.Component<StartSheetAttrs> = {
  view(vnode) {
    const {
      menu,
      highlightIndex,
      query,
      onQuery,
      onRun,
      onHighlight,
      onRunHighlight,
      onDismiss,
      failure,
      onReportBug,
    } = vnode.attrs;
    return m(
      Sheet,
      {
        name: "start",
        onDismiss,
        head: m("h2", { class: `${MODAL_TITLE_CLASS} px-4 pt-1.5 pb-2.5` }, START_SHEET_TITLE),
      },
      [
        m(
          "div",
          { class: fieldShellClass({ touch: true, multiline: true, extra: "mx-3 mb-1.5 shrink-0" }) },
          m("textarea", {
            "data-phone-start-field": "",
            rows: 1,
            enterkeyhint: "go",
            "aria-label": LAUNCHER_PLACEHOLDER,
            placeholder: LAUNCHER_PLACEHOLDER,
            value: query,
            class: `${BARE_INPUT_CLASS} max-h-30 resize-none py-1`,
            oninput: (event: InputEvent) => onQuery((event.target as HTMLTextAreaElement).value),
            onkeydown: (event: KeyboardEvent) => {
              if (event.key !== "Enter" || isLineBreakChord(event) || event.isComposing) return;
              event.preventDefault();
              onRunHighlight();
            },
          }),
        ),
        launcherFailureLine(failure, onReportBug),
        m(
          "div",
          {
            role: "menu",
            class: "phone-start-rows min-h-0 flex-1 overflow-y-auto pt-1 pb-(--desk-phone-safe-bottom)",
          },
          m(LauncherSections, {
            menu,
            highlightIndex,
            isApplePlatform: false,
            isSheet: true,
            onRun,
            onHighlight,
            onAppShortcutContextMenu: null,
          }),
        ),
      ],
    );
  },
};
