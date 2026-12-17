/**
 * The Getting Started page's root: it connects to the shell that frames it (reporting ``/`` and its
 * title once greeted; it has one page, so it declares no navigation and a navigate reloads it),
 * requests the template catalog once, and mounts the page. What a tile or a detail action starts
 * goes to the shell as ``shell:start-with-text``: the shell runs its launcher's primary text action
 * with it, so this page never names the app that takes it. Which tile or listing was used is told
 * to the shell for its activity log (``shell:onboarding-activity``): a key, never the text.
 */

import m from "mithril";
import "./style.css";
import { connectToShell } from "@imbue/workspace-ui/src/app_contract";
import type { ShellHandshake } from "@imbue/workspace-ui/src/app_contract";
import { createContextMenuOpener } from "@imbue/workspace-ui/src/components/contextMenuOpener";
import { installElementContextMenu } from "@imbue/workspace-ui/src/context_menu";
import { installCursorHidingWhileTyping } from "@imbue/workspace-ui/src/hideCursorWhileTyping";
import {
  ensureTemplateCatalogRequested,
  getTemplateCatalogState,
  retryTemplateCatalog,
} from "./models/TemplateCatalog";
import { GettingStartedPage } from "./views/GettingStartedPage";
import { wearThemeFromMessage } from "@imbue/workspace-ui/src/themes/themeClient";

export const PAGE_PATH = "/";
export const PAGE_TITLE = "Showcase";

function bootstrap(): void {
  let handshake: ShellHandshake | null = null;
  const connection = connectToShell({
    onTheme: (theme, revision, isPreview, workspaceColor) =>
      void wearThemeFromMessage({ theme, revision, isPreview, workspaceColor }),
    onHandshake: (received) => {
      handshake = received;
      connection.location(PAGE_PATH, PAGE_TITLE);
      // The handshake says whether Report a bug can work, which the page's failure line reads.
      m.redraw();
    },
  });
  window.addEventListener("focus", () => connection.focused());
  // The element menu (element-reference-menu plan section 8): a reference drafts through the shell.
  installElementContextMenu({ connection, handshake: () => handshake, open: createContextMenuOpener().open });
  // The pointer hides while text is typed into the search field.
  installCursorHidingWhileTyping(document);
  ensureTemplateCatalogRequested();
  const rootElement = document.getElementById("app");
  if (rootElement === null) return;
  m.mount(rootElement, {
    view: () =>
      m(GettingStartedPage, {
        catalog: getTemplateCatalogState(),
        onStartWithText: (text) => connection.startWithText(text),
        onRetryTemplates: retryTemplateCatalog,
        connection,
        onAction: (actionKind, actionKey) =>
          connection.reportOnboardingActivity({ kind: "getting_started_action", actionKind, actionKey }),
      }),
  });
}

window.addEventListener("load", bootstrap);
