/** Which icon of ``components/icons.ts`` an element draws, read off the DOM for a test. */
import { ICON_NAMES, iconPaths, type IconName } from "../components/icons";

const SVG_NAMESPACE = "http://www.w3.org/2000/svg";

/** The stroke icon whose paths the first ``<svg>`` in ``element`` holds; null when it holds none of them. */
export function drawnIcon(element: Element | null): IconName | null {
  const svg = element?.querySelector("svg") ?? null;
  if (svg === null) return null;
  const drawn = svg.innerHTML;
  const parsed = document.createElementNS(SVG_NAMESPACE, "svg");
  return (
    ICON_NAMES.find((name) => {
      parsed.innerHTML = iconPaths(name);
      return parsed.innerHTML === drawn;
    }) ?? null
  );
}
