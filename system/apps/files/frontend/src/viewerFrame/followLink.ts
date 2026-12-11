/**
 * Follow a link a viewer frame hands the page as a click on a link of the page itself is followed: framed by the
 * shell, the app contract's link rule (`app_contract.ts`) hands it on; on its own, the browser follows it.
 */
export function followLink(url: string, isNewWindow: boolean): void {
  const link = document.createElement("a");
  link.href = url;
  link.rel = "noopener noreferrer";
  if (isNewWindow) link.target = "_blank";
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
}
