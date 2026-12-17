/**
 * The Memory pages' root: one document for the list, a memory and the recent changes, which reads its path. Framed
 * by the workspace shell, it wears the theme the shell names, reports where it is (``shell:location``) once each
 * page's data is known and again whenever the shell greets it, and installs the element context menu. It reads its
 * memories again while it is on screen and at once when its window is focused or shown, and asks before a reload or
 * a close throws away text typed into a form.
 */

import m from "mithril";
import "./style.css";

import { connectToShell } from "@imbue/workspace-ui/src/app_contract";
import type { ShellHandshake } from "@imbue/workspace-ui/src/app_contract";
import { createContextMenuOpener } from "@imbue/workspace-ui/src/components/contextMenuOpener";
import { installElementContextMenu } from "@imbue/workspace-ui/src/context_menu";
import { installCursorHidingWhileTyping } from "@imbue/workspace-ui/src/hideCursorWhileTyping";
import { wearThemeFromMessage } from "@imbue/workspace-ui/src/themes/themeClient";

import { App, AppModel } from "./views/App";

function bootstrap(): void {
  const root = document.getElementById("app");
  if (root === null) return;
  let handshake: ShellHandshake | null = null;
  let isShellHidden = false;
  let location: [string, string] | null = null;
  let model: AppModel | null = null;
  const connection = connectToShell({
    onTheme: (theme, revision, isPreview, workspaceColor) =>
      void wearThemeFromMessage({ theme, revision, isPreview, workspaceColor }),
    onHandshake: (received) => {
      handshake = received;
      if (location !== null) connection.location(...location);
    },
    onShown: () => {
      isShellHidden = false;
      model?.refreshNow();
    },
    onHidden: () => {
      isShellHidden = true;
    },
  });
  installElementContextMenu({ connection, handshake: () => handshake, open: createContextMenuOpener().open });
  installCursorHidingWhileTyping(document);

  const app = new AppModel(
    window.location.pathname,
    {
      reportLocation: (path, title) => {
        location = [path, title];
        document.title = title;
        connection.location(path, title);
      },
      replacePath: (path) => window.history.replaceState(window.history.state, "", path),
      navigate: (path) => window.location.assign(path),
      isVisible: () => !isShellHidden && document.visibilityState === "visible",
    },
    () => m.redraw(),
  );
  model = app;
  window.addEventListener("focus", () => {
    connection.focused();
    app.refreshNow();
  });
  document.addEventListener("visibilitychange", () => app.refreshNow());
  window.addEventListener("beforeunload", (event) => {
    if (app.hasUnsavedText()) event.preventDefault();
  });
  m.mount(root, { view: () => m(App, { model: app, connection }) });
  void app.load();
}

window.addEventListener("load", bootstrap);
