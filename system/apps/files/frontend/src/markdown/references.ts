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

import { encodePath } from "../models/paths";

export type Reference =
  /** A file or folder the Files server serves, and the fragment the address named in it, as spelt there ("" for none). */
  | { readonly kind: "path"; readonly path: string; readonly fragment: string }
  /** Anywhere else a link may go. */
  | { readonly kind: "elsewhere"; readonly url: string }
  | { readonly kind: "none" };

const NOWHERE: Reference = { kind: "none" };

/** The first name of Files' own routes, which hold no file of the workspace. */
const FILES_ROUTES = "__files";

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
  if ((url.protocol === "http:" || url.protocol === "https:") && url.origin === origin) return pathOf(url);
  // The one scheme that runs script which the workspace's rule would hand on as another app's.
  if (url.protocol === "vbscript:") return NOWHERE;
  if (classifyLink(url.href, new URL(origin).host).kind === "unroutable") return NOWHERE;
  return { kind: "elsewhere", url: url.href };
}

/**
 * The path a URL of the Files origin names, read one name at a time. A name that decodes to hold a slash or a NUL, a
 * dot name, or an empty name anywhere but last would make the path name some other place once it is written back into
 * an address (a leading `//` is another host's), and no file has such a name, so such an address leads nowhere.
 */
function pathOf(url: URL): Reference {
  const [root, ...segments] = url.pathname.split("/");
  if (root !== "") return NOWHERE;
  const names: string[] = [];
  for (const [index, segment] of segments.entries()) {
    let name: string;
    try {
      name = decodeURIComponent(segment);
    } catch {
      return NOWHERE;
    }
    const isLast = index === segments.length - 1;
    const isOdd = name === "." || name === ".." || name.includes("/") || name.includes("\0");
    if (isOdd || (name === "" && !isLast)) return NOWHERE;
    names.push(name);
  }
  if (names[0] === FILES_ROUTES) return NOWHERE;
  return { kind: "path", path: `/${names.join("/")}`, fragment: url.hash.slice(1) };
}
