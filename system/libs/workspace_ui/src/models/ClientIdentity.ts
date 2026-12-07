/**
 * Client identity.
 *
 * Each browser gets a stable uuid, its browser id (minted once, kept in localStorage). A client is
 * one person's view of the workspace in one browser: the shell names a page's client from its
 * browser id and who is signed in (desktop-interface contracts.md section 1), and a page that
 * runs outside the shell is the client its browser id names. The active desktop is module state
 * only: the shell's client record is its source (section 4.3), and a framed page takes both from
 * the shell's handshake, so two windows of one browser land on the same desktop. The identity
 * travels with every chat message and with the WebSocket `client_state` registration, so the
 * server (and agents, via `workspace-layout context`) can attribute requests to a client and its
 * desktop.
 */

// Imbue Studio writes this key before the shell boots (desktop-interface contracts.md, section 1).
const CLIENT_ID_STORAGE_KEY = "si-client-id";

let cachedClientId: string | null = null;

/** The id this browser keeps for itself, whoever is signed in. */
export function getBrowserId(): string {
  const stored = localStorage.getItem(CLIENT_ID_STORAGE_KEY);
  if (stored) return stored;
  const minted =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `client-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  localStorage.setItem(CLIENT_ID_STORAGE_KEY, minted);
  return minted;
}

/** The client this page is: the one the shell handed it, else the one its browser id names. */
export function getClientId(): string {
  if (cachedClientId === null) cachedClientId = getBrowserId();
  return cachedClientId;
}

// The active desktop id, while the page lives. Only the shell's handshake sets it (see
// adoptClientIdentity); the empty string means no handshake has been adopted yet, either
// because the shell has not greeted this page or because the page is not framed by it.
let activeDesktopId = "";

export function getActiveDesktopId(): string {
  return activeDesktopId;
}

export interface AdoptedClientIdentity {
  clientId: string;
  desktopId: string;
}

/**
 * Take on the identity the shell handed this page in its handshake (an app page framed by
 * the shell). The chat document runs on its own origin with its own local storage, so
 * minting an id of its own would make one browser two clients; the shell's id and desktop
 * are the truth. Nothing is written to storage: the identity is the shell's to keep.
 */
export function adoptClientIdentity(identity: AdoptedClientIdentity): void {
  cachedClientId = identity.clientId;
  activeDesktopId = identity.desktopId;
}
