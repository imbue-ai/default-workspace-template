/**
 * The page's look as the markdown frame wears it: the theme's value for each name the frame's styles use, read off the
 * page's root, and read again whenever the page may have put on another theme. A theme comes as a stylesheet the
 * page's head gains (or loses), and only reads true once that stylesheet has loaded (`themeClient.ts`), so a change of
 * the head, a load in the page, or a change of the root's attributes each prompts a read, once the change has settled.
 */

import type { ThemeValues } from "./protocol";

/** The names the frame's styles use (`frame/markdown.css`). */
export const THEME_NAMES: readonly string[] = [
  "color-scheme",
  "--color-content",
  "--color-content-subtle",
  "--color-border-subtle",
  "--color-border",
  "--color-border-strong",
  "--color-surface-sunken",
  "--color-surface-primary-bold",
  "--color-surface-accent-bold",
  "--_state-hover-accent",
  "--font-sans",
  "--font-mono",
  "--font-weight-regular",
  "--font-weight-bold",
  "--radius-sm",
  "--radius-md",
];

export function themeValuesOf(page: Document): ThemeValues {
  const style = getComputedStyle(page.documentElement);
  return Object.fromEntries(THEME_NAMES.map((name) => [name, style.getPropertyValue(name).trim()]));
}

/** Hear the page's look whenever it changes; the answer stops hearing it. */
export function watchTheme(page: Document, onChange: (values: ThemeValues) => void): () => void {
  let last = JSON.stringify(themeValuesOf(page));
  let isPending = false;
  const read = (): void => {
    isPending = false;
    const values = themeValuesOf(page);
    const serialized = JSON.stringify(values);
    if (serialized === last) return;
    last = serialized;
    onChange(values);
  };
  // After the change's own handlers have run: a theme that loads drops the stylesheet it replaces only then.
  const prompt = (): void => {
    if (isPending) return;
    isPending = true;
    setTimeout(read, 0);
  };
  const observer = new MutationObserver(prompt);
  observer.observe(page.head, { childList: true });
  observer.observe(page.documentElement, { attributes: true });
  page.addEventListener("load", prompt, true);
  return () => {
    observer.disconnect();
    page.removeEventListener("load", prompt, true);
  };
}
