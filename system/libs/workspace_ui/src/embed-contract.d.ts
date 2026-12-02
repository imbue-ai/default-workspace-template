/**
 * Type surface for the vendored Imbue Studio embed contract module (see the vite
 * alias in vite.config.ts). The implementation is plain JS shipped by Imbue Studio
 * (mngr's `apps/minds/imbue/minds/desktop_client/static/embed_contract.js`);
 * this declaration mirrors its exports -- update both together.
 */
declare module "@minds/embed-contract" {
  export const CONTRACT_VERSION: string;

  export const OPEN_REQUEST_MODAL: "minds:open-request-modal";
  export const OPEN_HELP: "minds:open-help";
  export const OPEN_AI_KEYS_PAGE: "minds:open-ai-keys-page";
  export const BRING_APP_TO_FRONT: "minds:bring-app-to-front";
  export const CLOSE_ACTIVE_TAB: "minds:close-active-tab";
  export const OPEN_AI_KEYS_ACK: "minds:open-ai-keys-ack";
  // The verdicts message (contract v3). The vendored snapshot may lack it --
  // consumers probe the namespace before reading it (see embed.ts) rather
  // than named-importing, which would fail the build.
  export const PERMISSION_RESOLUTIONS: "minds:permission-resolutions";
  export const MAX_PERMISSION_RESOLUTION_ENTRIES: number;
  export const OPEN_SHARE_SETTINGS: "minds:open-share-settings";
  // The focus-chat message (contract v4). Probed like PERMISSION_RESOLUTIONS.
  export const FOCUS_CHAT: "minds:focus-chat";
  // The readiness announcement (contract v5). Probed like the two above.
  export const WORKSPACE_READY: "minds:workspace-ready";
  // The chat-on-screen report (contract v15). Probed like the ones above.
  export const CHAT_ON_SCREEN: "minds:chat-on-screen";
  // The provider-chooser-on-screen report (contract v16). Probed like the ones above.
  export const PROVIDER_CHOOSER_ON_SCREEN: "minds:provider-chooser-on-screen";
  // The first-run provider step report and the chrome's cover time for its end (contract v17). Probed like the ones above.
  export const FIRST_RUN_PROVIDER_STEP: "minds:first-run-provider-step";
  export const FIRST_RUN_EXIT_COVER_MS: number;
  // The pull-out window set (contract v6). Probed like the ones above.
  export const POP_OUT_WINDOW: "minds:pop-out-window";
  export const WINDOW_DRAG_STARTED: "minds:window-drag-started";
  export const WINDOW_DRAG_ENDED: "minds:window-drag-ended";
  export const DETACHED_WINDOWS: "minds:detached-windows";
  export const EMBEDDER_CAPABILITIES: "minds:embedder-capabilities";
  export const REATTACH_WINDOW: "minds:reattach-window";
  export const TEAR_OUT: "minds:tear-out";
  // The provider sign-in set (contract v7). Probed like the ones above.
  export const PROVIDER_SIGN_IN: "minds:provider-sign-in";
  export const PROVIDER_SIGN_IN_ACK: "minds:provider-sign-in-ack";
  export const PROVIDER_SIGN_IN_END: "minds:provider-sign-in-end";
  // The link a popup was turned into, and an external one the workspace hands back (contract v8). Probed like the
  // ones above.
  export const OPEN_LINK: "minds:open-link";
  export const OPEN_EXTERNAL: "minds:open-external";
  export const MAX_OPEN_LINK_URL_LENGTH: number;
  // The immersive-mode pair (contract v12, the Screen integration spec). Probed like the ones above.
  export const IMMERSIVE_REQUEST: "minds:immersive-request";
  export const IMMERSIVE_CHANGED: "minds:immersive-changed";
  export const MAX_IMMERSIVE_ERROR_LENGTH: number;
  // The chrome ring a workspace's tour asks for (contract v9). Probed like the ones above.
  export const HIGHLIGHT_CHROME: "minds:highlight-chrome";
  // Opening the chrome's settings for files shared from the user's computer (contract v11). Probed like the ones above.
  export const OPEN_LOCAL_FILES: "minds:open-local-files";
  // Opening the chrome's workspace settings at a group (contract v18). Probed like the ones above.
  export const OPEN_WORKSPACE_SETTINGS: "minds:open-workspace-settings";
  // The voice service's eight types and their bounds (contract v21). Probed like the ones above.
  export const VOICE_DESCRIBE: "minds:voice-describe";
  export const VOICE_CONNECT: "minds:voice-connect";
  export const VOICE_SEND: "minds:voice-send";
  export const VOICE_CLOSE: "minds:voice-close";
  export const VOICE_OFFER: "minds:voice-offer";
  export const VOICE_CONNECTED: "minds:voice-connected";
  export const VOICE_MESSAGE: "minds:voice-message";
  export const VOICE_CLOSED: "minds:voice-closed";
  export const VOICE_ID_PATTERN: RegExp;
  export const MAX_VOICE_AUDIO_BYTES: number;

  export const REQUEST_ID_PATTERN: RegExp;
  export const AGENT_ID_PATTERN: RegExp;
  export const HOST_ID_PATTERN: RegExp;
  export const SERVICE_NAME_PATTERN: RegExp;

  export type ContractMessage = { type: string } & Record<string, unknown>;

  export interface ContractEndpoint {
    send(type: string, payload?: Record<string, unknown>): void;
    dispose(): void;
  }

  export function createWorkspaceEndpoint(options: {
    handlers?: Record<string, (message: ContractMessage) => void>;
  }): ContractEndpoint;

  export function createEmbedderEndpoint(options: {
    getFrameWindow: () => Window | null;
    isExpectedOrigin?: (origin: string) => boolean;
    handlers?: Record<string, (message: ContractMessage) => void>;
  }): ContractEndpoint;
}
