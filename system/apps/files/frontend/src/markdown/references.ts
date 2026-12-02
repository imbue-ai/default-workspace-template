/**
 * Where a link or a picture a markdown file names leads, its address read against the file's own address on the
 * page's origin, as a browser reads one on a page served at that address.
 *
 * An address on that origin, a path, or a `file:` URL of this machine names a file or folder the Files server serves;
 * one to the web, mail, a phone or another app's scheme leads elsewhere, by the workspace's link rule (`workspace_ui`'s
 * `classifyLink`); anything else leads nowhere.
 */

import { LOCAL_HOSTNAMES } from "@imbue/workspace-ui/src/app_contract";
import { classifyLink } from "@imbue/workspace-ui/src/links";

import { decodePathname, encodePath } from "../models/paths";

export type Reference =
  /** A file or folder the Files server serves, and the fragment the address named in it, as spelt there ("" for none). */
  | { readonly kind: "path"; readonly path: string; readonly fragment: string }
  /** Anywhere else a link may go. */
  | { readonly kind: "elsewhere"; readonly url: string }
  | { readonly kind: "none" };

const NOWHERE: Reference = { kind: "none" };

/** Where Files' own routes are, which hold no file of the workspace. */
const FILES_ROUTES = "/__files/";

export function referenceOf(address: string, filePath: string, origin: string): Reference {
  let url: URL;
  try {
    url = new URL(address, `${origin}${encodePath(filePath)}`);
  } catch {
    return NOWHERE;
  }
  if (url.protocol === "file:") {
    return url.hostname === "" || LOCAL_HOSTNAMES.has(url.hostname.toLowerCase()) ? pathOf(url) : NOWHERE;
  }
  if (url.origin === origin) return pathOf(url);
  // The one scheme that runs script which the workspace's rule would hand on as another app's.
  if (url.protocol === "vbscript:") return NOWHERE;
  if (classifyLink(url.href, new URL(origin).host).kind === "unroutable") return NOWHERE;
  return { kind: "elsewhere", url: url.href };
}

function pathOf(url: URL): Reference {
  const path = decodePathname(url.pathname);
  return path.startsWith(FILES_ROUTES) ? NOWHERE : { kind: "path", path, fragment: url.hash.slice(1) };
}
