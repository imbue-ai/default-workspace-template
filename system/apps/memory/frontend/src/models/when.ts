/** When something happened, in the words the pages show it with. */

function startOfDay(time: Date): number {
  return new Date(time.getFullYear(), time.getMonth(), time.getDate()).getTime();
}

/** "Today at 2:03 PM", "Yesterday at ...", or the date and the time, as Files says when a file changed;
 *  ``isMidSentence`` starts "today" and "yesterday" with a small letter. */
export function whenText(iso: string, now: Date = new Date(), locale?: string, isMidSentence = false): string {
  const when = new Date(iso);
  const clock = when.toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
  const dayDelta = Math.round((startOfDay(now) - startOfDay(when)) / 86_400_000);
  if (dayDelta === 0) return `${isMidSentence ? "today" : "Today"} at ${clock}`;
  if (dayDelta === 1) return `${isMidSentence ? "yesterday" : "Yesterday"} at ${clock}`;
  const date = when.toLocaleDateString(locale, { day: "numeric", month: "short", year: "numeric" });
  return `${date} at ${clock}`;
}
