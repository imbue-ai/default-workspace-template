// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { afterEach, describe, expect, it } from "vitest";
import m from "mithril";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import { ComposerNotice } from "./ComposerNotice";
import type { ComposerNoticeAttrs, ComposerNoticeButton } from "./ComposerNotice";

const SHELL: ComposerNoticeAttrs["connection"] = {
  hasShell: () => true,
  askAgent: () => Promise.resolve({ isOpened: true }),
  canReportBug: () => false,
  reportBug: () => undefined,
};

const FAILED = { message: "Couldn't interrupt the agent.", details: "HTTP 500", isHelpOwed: true };

function button(label: string): ComposerNoticeButton {
  return { label, onclick: () => undefined };
}

/** The variant of each of the notice's buttons but its dismiss control, in order. */
function variantsOf(buttons: readonly ComposerNoticeButton[]): (string | null)[] {
  const root = mountView(() =>
    m(ComposerNotice, {
      tone: "danger",
      message: FAILED.message,
      details: FAILED.details,
      buttons,
      remedies: {
        failure: FAILED,
        request: { whatFailed: FAILED.message, details: FAILED.details },
        isAgentWithheld: false,
      },
      connection: SHELL,
      isBusy: false,
      onDismiss: () => undefined,
    }),
  );
  return Array.from(root.querySelectorAll(".composer-notice-actions button"), (node) =>
    node.getAttribute("data-variant"),
  );
}

afterEach(unmountViews);

describe("the composer notice's buttons", () => {
  it("makes the first primary and every other secondary, the ask included", () => {
    expect(variantsOf([button("Restart"), button("Turn on Source view")])).toEqual([
      "primary",
      "secondary",
      "secondary",
    ]);
  });

  it("makes the ask primary when the notice has no way forward of its own", () => {
    expect(variantsOf([])).toEqual(["primary"]);
  });
});
