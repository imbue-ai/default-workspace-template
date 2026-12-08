/**
 * Where the composer's "Connect your data" takes the user.
 *
 * The Imbue Studio chrome opens Settings at its Add connection when a page asks (embed contract v21). A desktop
 * chrome from before that opens its settings for the files shared from the user's computer, the nearest place it
 * has. The shell's handshake says which of the two a chrome opens, and the chrome says it again whenever it says
 * what it can do.
 */

import { OPEN_CONNECTIONS, OPEN_LOCAL_FILES, sendToEmbedder } from "@imbue/workspace-ui/src/embed";

/** What the chrome above this page said it opens. */
export interface ConnectDataCapabilities {
  opensConnections: boolean;
  opensLocalFiles: boolean;
}

let said: ConnectDataCapabilities = { opensConnections: false, opensLocalFiles: false };

export function noteConnectDataCapabilities(capabilities: ConnectDataCapabilities): void {
  said = { opensConnections: capabilities.opensConnections, opensLocalFiles: capabilities.opensLocalFiles };
}

/**
 * What "Connect your data" asks the chrome to open, or null where no chrome above this page opens a place to connect
 * the user's data: a direct visit, a workspace someone else shared, a browser's chrome from before Add connection.
 */
export function connectDataOpener(): (() => void) | null {
  if (said.opensConnections) return () => sendToEmbedder(OPEN_CONNECTIONS);
  // CLEANUP: drop the Local files fallback (and opensLocalFiles here) once no supported Imbue Studio desktop app
  // predates embed contract version 21.
  if (said.opensLocalFiles) return () => sendToEmbedder(OPEN_LOCAL_FILES);
  return null;
}
