/** The text a sighted reader sees in ``element``: its text without what is there for a screen reader only. */
export function shownText(element: Element | null): string {
  if (element === null) return "";
  const copy = element.cloneNode(true) as Element;
  for (const hidden of copy.querySelectorAll(".sr-only")) hidden.remove();
  return copy.textContent ?? "";
}
