/**
 * Inside a viewer frame, the viewer's one line to the page: the port the frame's bootstrap (`frameDocument.ts`) was
 * handed with the viewer's code. What comes on it comes from the page alone, and it dies with this document, so a
 * document that takes this one's place, by a link or otherwise, has no line to the page at all.
 */
export function pagePort(): MessagePort {
  const port: unknown = Reflect.get(globalThis, "pagePort");
  if (!(port instanceof MessagePort)) throw new Error("The frame's bootstrap handed the viewer no port to the page.");
  return port;
}
