/**
 * The Onboarding checklist page's root: it connects to the shell that frames it (reporting ``/`` and its title
 * once greeted; it has one page, so it declares no navigation), keeps the items current (``models/ChecklistItems``),
 * mounts the page, and tells the shell how tall the list is once the items are read (``models/contentHeight``). A
 * click on an entry asks, through the shell or the Imbue Studio chrome above it, for that item's pointer, the tour,
 * or for connecting data a request for help the shell takes to the main chat (``models/pointers``); the page names
 * no app.
 */

import m from "mithril";
import "./style.css";
import { connectToShell } from "@imbue/workspace-ui/src/app_contract";
import type { ShellHandshake } from "@imbue/workspace-ui/src/app_contract";
import { createContextMenuOpener } from "@imbue/workspace-ui/src/components/contextMenuOpener";
import { installElementContextMenu } from "@imbue/workspace-ui/src/context_menu";
import {
  EMBEDDER_CAPABILITIES,
  OPEN_SHARE_SETTINGS,
  sendToEmbedder,
  setEmbedderMessageHandler,
} from "@imbue/workspace-ui/src/embed";
import { wearThemeFromMessage } from "@imbue/workspace-ui/src/themes/themeClient";
import { ChecklistReader, ITEMS_READ_INTERVAL_MS, fetchChecklistItems } from "./models/ChecklistItems";
import { ContentHeightReporter } from "./models/contentHeight";
import { showPointer } from "./models/pointers";
import type { PointerChannels } from "./models/pointers";
import { CONTENT_ATTRIBUTE, ChecklistPage, PAGE_TITLE } from "./views/ChecklistPage";

const PAGE_PATH = "/";

function bootstrap(): void {
  const rootElement = document.getElementById("app");
  if (rootElement === null) return;
  let handshake: ShellHandshake | null = null;
  // Whether the chrome said it draws coach marks on its own controls: read off the handshake by a page greeted
  // after the chrome spoke, and off the chrome's own word, which the shell passes on, by one already open.
  let showsCoachMarks = false;
  const reader = new ChecklistReader({ fetchItems: fetchChecklistItems, redraw: () => m.redraw() });
  const contentHeight = new ContentHeightReporter((height, width) => connection.contentHeight(height, width));
  const connection = connectToShell({
    onTheme: (theme, revision, isPreview, workspaceColor) =>
      void wearThemeFromMessage({ theme, revision, isPreview, workspaceColor }),
    onHandshake: (received) => {
      handshake = received;
      showsCoachMarks = received.showsCoachMarks;
      connection.location(PAGE_PATH, PAGE_TITLE);
      contentHeight.noteGreeted();
      m.redraw();
    },
    onShown: () => reader.noteShownByShell(true),
    onHidden: () => reader.noteShownByShell(false),
  });
  setEmbedderMessageHandler(EMBEDDER_CAPABILITIES, (message) => {
    showsCoachMarks = message.showsCoachMarks === true;
    m.redraw();
  });
  window.addEventListener("focus", () => {
    connection.focused();
    reader.noteFocused();
  });
  document.addEventListener("visibilitychange", () =>
    reader.noteDocumentVisible(document.visibilityState === "visible"),
  );
  setInterval(() => reader.tick(), ITEMS_READ_INTERVAL_MS);
  installElementContextMenu({ connection, handshake: () => handshake, open: createContextMenuOpener().open });
  const channels: PointerChannels = {
    sendMessage: (type, fields) => connection.sendMessage(type, fields),
    showCoachCard: (text, place) => connection.showCoachCard(text, place),
    openShareSettings: (coachMark) => sendToEmbedder(OPEN_SHARE_SETTINGS, { coachMark }),
    startWithText: (text) => connection.startWithText(text),
    startTour: () => connection.startTour(),
  };
  m.mount(rootElement, {
    view: () =>
      m(ChecklistPage, {
        items: reader.getItems(),
        showsCoachMarks,
        onPick: (itemId) => showPointer(itemId, channels),
      }),
  });
  // Before the items are read the box holds only its padding, which is no height to fit a window to.
  const content = rootElement.querySelector(`[${CONTENT_ATTRIBUTE}]`);
  if (content !== null) {
    new ResizeObserver(() => {
      if (reader.getItems() === null) return;
      const { height, width } = content.getBoundingClientRect();
      contentHeight.noteSize(height, width);
    }).observe(content);
  }
  void reader.read();
}

window.addEventListener("load", bootstrap);
