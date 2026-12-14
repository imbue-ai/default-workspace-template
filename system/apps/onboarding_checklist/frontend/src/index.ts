/**
 * The Onboarding checklist page's root: it connects to the shell that frames it (reporting ``/`` and its title
 * once greeted; it has one page, so it declares no navigation), keeps the items current (``models/ChecklistItems``),
 * mounts the page, and keeps the shell told how tall the list is once the items are read (the contract's
 * ``reportContentHeight``). A click on an entry asks, through the shell or the Imbue Studio chrome above it, for
 * that item's pointer, the tour, or for connecting data a request for help the shell takes to the main chat, and
 * tells the shell of the click (``models/pointers``); the page names no app. Each item the page shows done is told
 * to the shell too (``models/doneReports``).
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
import { pickItem } from "./models/pointers";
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
  // Before the items are read the box holds only its padding, which is no height to draw a window at, so its
  // height is reported from the first read that brings the list.
  let isListHeightReported = false;
  const reader = new ChecklistReader({
    fetchItems: fetchChecklistItems,
    redraw: () => {
      m.redraw();
      if (isListHeightReported || reader.getItems() === null) return;
      const content = rootElement.querySelector(`[${CONTENT_ATTRIBUTE}]`);
      if (content === null) return;
      isListHeightReported = true;
      connection.reportContentHeight(content);
    },
  });
  const connection = connectToShell({
    onTheme: (theme, revision, isPreview, workspaceColor) =>
      void wearThemeFromMessage({ theme, revision, isPreview, workspaceColor }),
    onHandshake: (received) => {
      handshake = received;
      showsCoachMarks = received.showsCoachMarks;
      connection.location(PAGE_PATH, PAGE_TITLE);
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
    reportClick: (itemId, isDone) =>
      connection.reportOnboardingActivity({ kind: "checklist_item_clicked", itemId, isDone }),
  };
  m.mount(rootElement, {
    view: () =>
      m(ChecklistPage, {
        items: reader.getItems(),
        showsCoachMarks,
        onPick: (item) => pickItem(item, channels),
        onItemShownDone: (itemId) => connection.reportOnboardingActivity({ kind: "checklist_item_done", itemId }),
      }),
  });
  void reader.read();
}

window.addEventListener("load", bootstrap);
