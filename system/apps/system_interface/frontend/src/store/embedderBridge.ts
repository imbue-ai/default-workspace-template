/**
 * The desktop's side of what the Imbue Studio chrome says it can do and of immersive mode (the Screen
 * integration spec, section 5): the capabilities announcement feeds the store's capability flags, a
 * ``minds:immersive-changed`` lands in the store, and the store's immersive requests go out through the embed
 * module; a ``minds:workspace-color`` asks the shell to reread the workspace colour; and where the chrome says one of
 * its own controls is (``minds:chrome-anchor-box``) lands in the store, for the tour's cards about it. Kept apart from
 * the page's bootstrap so a test can drive it over a fake embedder.
 */

import { SHELL_CHROME_ANCHORS, pageBoxOf } from "@imbue/workspace-ui/src/app_contract";
import type { ShellChromeAnchor } from "@imbue/workspace-ui/src/app_contract";
import {
  CHROME_ANCHOR_BOX,
  EMBEDDER_CAPABILITIES,
  FIRST_RUN_EXIT_COVER_MS,
  FIRST_RUN_PROVIDER_STEP,
  IMMERSIVE_CHANGED,
  IMMERSIVE_REQUEST,
  IS_CHROME_ANCHOR_BOX_DELIVERED,
  LOCATE_CHROME_ANCHOR,
  sendToEmbedder,
  setEmbedderMessageHandler,
  WORKSPACE_COLOR,
} from "@imbue/workspace-ui/src/embed";
import { refreshWorkspaceColor } from "../model/api";
import type { DesktopStore, ImmersiveBridge } from "./DesktopStore";
import { noteChromeWashesExit } from "../model/firstRunCover";
import type { FirstRunChrome } from "../model/firstRunCover";

/** The first run's provider step, as the embedding chrome hears of it. */
export const firstRunChrome: FirstRunChrome = {
  report: (isPending) => sendToEmbedder(FIRST_RUN_PROVIDER_STEP, { isPending }),
  coverMs: FIRST_RUN_EXIT_COVER_MS,
  schedule: (run, delayMs) => {
    setTimeout(run, delayMs);
  },
};

/** The shell's side of the immersive conversation: every ask goes to the embedding chrome. */
export const immersiveBridge: ImmersiveBridge = {
  requestImmersive: (windowId, isOn) => sendToEmbedder(IMMERSIVE_REQUEST, { windowId, on: isOn }),
};

/** Ask the chrome where its control ``anchor`` is, when it said it answers; its answer lands in ``store``. */
export function locateChromeAnchor(store: DesktopStore, anchor: ShellChromeAnchor): void {
  if (store.getLocatesChromeAnchors()) sendToEmbedder(LOCATE_CHROME_ANCHOR, { anchor });
}

/** Register the handlers for the chrome's capabilities, its immersive-mode changes and where it says its controls
 *  are, feeding ``store``. A shell no chrome frames (``isFramed`` false: opened at its sharing URL) is in a browser
 *  tab of its own, whose native menu shows for any right-click a page leaves alone. */
export function connectEmbedderToStore(store: DesktopStore, isFramed: boolean): void {
  if (!isFramed) store.setDrawsContextMenus(true);
  setEmbedderMessageHandler(EMBEDDER_CAPABILITIES, (message) => {
    store.setCanPopOut(message.canPopOut === true);
    store.setOutsideLinkCapabilities({
      opensExternalLinks: message.opensExternalLinks === true,
      opensCustomSchemeLinks: message.opensCustomSchemeLinks === true,
    });
    store.setOpensLocalFiles(message.opensLocalFiles === true);
    store.setOpensWorkspaceSettings(message.opensWorkspaceSettings === true);
    store.setShowsCoachMarks(message.showsCoachMarks === true);
    store.setDeclinesProviderRelay(message.declinesProviderRelay === true);
    store.setLocatesChromeAnchors(message.locatesChromeAnchors === true && IS_CHROME_ANCHOR_BOX_DELIVERED);
    store.setGrantsMicrophoneOnRequest(message.grantsMicrophoneOnRequest === true);
    store.setCanImmerse(message.immersive === true);
    store.setCanReportBug(message.opensHelp === true);
    store.setDrawsContextMenus(message.drawsContextMenus === true);
    store.setEmbedderPresent(true);
    noteChromeWashesExit(message.washesFirstRunExit === true, firstRunChrome);
  });
  setEmbedderMessageHandler(WORKSPACE_COLOR, (message) => {
    void refreshWorkspaceColor(typeof message.hex === "string" ? message.hex : null).catch((error: unknown) => {
      console.warn("[si] could not refresh the workspace colour", error);
    });
  });
  setEmbedderMessageHandler(CHROME_ANCHOR_BOX, (message) => {
    const anchor = SHELL_CHROME_ANCHORS.find((known) => known === message.anchor);
    if (anchor !== undefined) store.noteChromeAnchorBox(anchor, pageBoxOf(message.box));
  });
  setEmbedderMessageHandler(IMMERSIVE_CHANGED, (message) => {
    store.onImmersiveChanged({
      isOn: message.on === true,
      isKeyboardLocked: message.keyboardLocked === true,
      error: typeof message.error === "string" && message.error !== "" ? message.error : null,
    });
  });
}
