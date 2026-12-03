/**
 * The Changes page's root. Framed by the workspace shell, it reports where it is (``shell:location``) and installs
 * the element context menu. Closing or leaving the page counts as leaving the app on screen.
 */

import m from "mithril";
import "./style.css";

import { connectToShell } from "@imbue/workspace-ui/src/app_contract";
import type { ShellHandshake } from "@imbue/workspace-ui/src/app_contract";
import { createContextMenuOpener } from "@imbue/workspace-ui/src/components/contextMenuOpener";
import { installElementContextMenu } from "@imbue/workspace-ui/src/context_menu";

import { App, ChangesModel } from "./views/App";

function bootstrap(): void {
  const root = document.getElementById("app");
  if (root === null) return;
  let handshake: ShellHandshake | null = null;
  const connection = connectToShell({
    onHandshake: (received) => {
      handshake = received;
      connection.location(window.location.pathname, "Changes");
    },
  });
  window.addEventListener("focus", () => connection.focused());
  installElementContextMenu({ connection, handshake: () => handshake, open: createContextMenuOpener().open });

  const model = new ChangesModel(() => m.redraw());
  m.mount(root, { view: () => m(App, { model }) });
  window.addEventListener("pagehide", () => model.leaveOnClose());
  void model.load();
}

window.addEventListener("load", bootstrap);
