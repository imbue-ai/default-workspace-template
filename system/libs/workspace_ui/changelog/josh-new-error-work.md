A failed request inside a workspace is now told the same way everywhere: a sentence of ours on screen, and the status and the server's own text behind a collapsed "See details".

- One reader for every failed request, REST helper or chat request alike: a route's `user_facing_message` (a sentence written for people, shown as written), else its `detail` (a reason, kept behind "See details"), else no answer (nothing answered, or a gateway status with no reason of the server's), else nothing at all.

- One function words it, from what the screen says failed: a request nothing answered says "The workspace didn't answer. Try again in a moment." for a read and "The workspace didn't answer. This may not have gone through." for a change, never prefixed with what failed; a refusal with a reason says what failed ("This window couldn't be closed."); anything else says what failed, then "Try again.". A sentence says to try again only where the person retries by doing it again: a caller whose Try again button (or open dialog's own button) sits beside it, or where nothing can retry it, passes `retry: "button"` or `retry: "none"` and gets the sentence without it. These replace "HTTP 500", "request failed (HTTP 503)", "could not reach the workspace", "unknown error" and the gateway sentence that claimed "nothing was changed", which the workspace cannot know: Imbue Studio's forward proxy can send a gateway status after the request arrived.

- A failure the server did not explain, and one it wrote a sentence about, owes the person help beyond its own words, so its note stays on screen. A request nothing answered and a refusal with only a reason do not, nor does a sentence whose answer says `routine: true` (ordinary operation the sentence fully explains, such as an app still starting, so nothing is broken). A `detail` that only repeats the sentence stays out of "See details", which then holds the status alone.

- A screen not yet worded this way keeps showing the server's own reason: a failed request's error message, and `describeRequestError`, are still the route's `detail`, with our sentence only where the route gave none.

- A new piece for the screens that adopt it: `SeeDetails`, a disclosure (a quiet caption trigger with its chevron, which follows its container's alignment and stays put when opened, and the text left-aligned in literal type on the sunken surface, or in the inverse colours on a toast with `onInverse`), also drawn by `NoticeDialog` from its new `details`.

- The toast stack (`components/toasts.ts`) draws lasting toasts on the floating `neutral-bold` banner every toast is: a toast that stays until dismissed, with a close control, a collapsed "See details", and its buttons ("Try again", ...), which the queue (`models/toasts.ts`) holds at most three of. A button dismisses its toast once pressed. `ToastQueue.show` answers the toast's id, so a caller can take its note down once the failure is over. The queue replaces a toast that says the same as one already up (message and details) rather than stacking it. A plain toast takes no press unless the page sets `closesPlainToasts`, which gives it a close button, or it carries details: it then shows "See details" and a close button, and stays once the details are opened (`ToastQueue.hold`, through `Toasts`' `onHold`).

- `requestJson`, `getJson` and `postJson` throw the same `HttpError` for a refusal and for a request nothing answered, a GET read as a read and any other method as a change.

- A download that fails reads like the rest of the error copy: `Couldn't download "notes.txt".`, followed by the server's own words when it answered in plain text (the chat's image lightbox, the avatar chooser and Files share it).

- Toasts sit on a layer of their own, `z-toast` (`--layer-toast`), above an open dialog and its backdrop and below menus and tooltips, so a toast a dialog's failed Save raises can be read and pressed without dismissing the dialog, whatever order a page mounts them in.

A failure that owes the person help can offer "Report a bug", which opens Imbue Studio's bug report with the failure attached. Every "Report a bug" draws Lucide's bug before its words, as Imbue Studio's own does.

- "Report a bug" is offered only where the embedder said `opensHelp` in its capabilities, so it stays hidden in a shared visit, the hosted web client and an older desktop app. The report carries the failure it is about: the sentence on screen and what its "See details" holds, attached as the bug report's details (`minds:open-help`'s `errorDetails`, cut to the embed contract's 16384 characters).

- App pages learn it from the shell: the handshake now says `canReportBug` (false for a page of a user's own app), and the connection gains `canReportBug()` and `reportBug({message, details})` (which sends the new `shell:report-bug` with that failure).

- New pieces for the screens that adopt them: the `bug` icon, a toast button's optional `icon` (`ToastAction.icon`), the `ReportBugButton` component, which renders nothing where it could not work and takes the failure it reports, and `report-bug.ts`, which the shell opens the bug report with.

- A lasting toast whose failure owes help says so (`isHelpOwed`), and the toast stack draws "Report a bug" on it whenever the page passes `onReportBug`, decided as it draws, so a toast that went up before the page knew it could open a bug report gains the button once it does. A caller withholds it from a failure a user's own app caused (`isBugReportWithheld`). "Report a bug" leaves its toast up once pressed, so the toast's other buttons still apply.

A failure can offer "Ask an agent to fix this", which sends the failure to an agent as its task, and a render that failed has one shared in-page failure state.

- `askAgentToFix(connection, {whatFailed, details, instruction?})` in the app contract sends an agent a message, written as Imbue Studio about the user ("Imbue Studio showed the user this failure: ..."), that says what the person was shown, quotes the details as they are, and says what to do: find and fix the fault and tell the user what changed, or the `instruction` the request names (a request about a notice that reports no failure says `shown: "notice"`, and its lead says "this notice"). It goes through the new `shell:ask-agent` (the connection's `askAgent(text, delivery?)`; `askAgentToFix(connection, request, delivery?)`), to the chat about the app the page belongs to, which opens beside the page's window, or to the main chat when the app is internal, no app takes an ask, or the delivery is `main-chat`; the `draft` delivery leaves it unsent in a chat's message box. Plain-HTML pages use it from `/_static/app_contract.js`.

- It answers a promise of `StartOutcome` that settles on the shell's `shell:ask-agent-result` (the window opened, or the failure), or as not answered when a handshake from a shell that started again comes first (the handshake now carries the shell's `shellId`, the same across its re-sent greetings) or the page disconnects. The shell toasts a refused ask, with "Draft it in a chat" and "Report a bug" where it owes help; no page draws it.

- `AskAgentToFixButton` renders nothing without a shell. It reads "Asking an agent…", disabled, until the ask settles.

- The connection's `startWithText(text)` (`shell:start-with-text`, the main chat) now answers the same way, through `shell:start-with-text-result`, so its button can show it pending too.

- A toast button marked `keepsToast` (one that hands the failure on, such as "Ask an agent to ...") leaves its toast up once pressed, after which the toast's other buttons still apply, until it is delivered: its `run` may answer a promise of how the hand-off went (`"delivered"` or `"not-delivered"`), and the toast goes once it was delivered, as the toast's own "Ask an agent to fix this" does once the ask's chat opened (`onAskAgent` answers the ask's `StartOutcome`). An action may say it is `pending`: while its `isPending()` holds, its button is drawn disabled under its pending label ("Asking an agent…").

- Every ask runs the workspace's assist flow (`/assist`, which also reports a fault in built-in code to Imbue). `assistRequest(text, origin?)` writes the message an agent reads: the command first, then the app and the window the ask was pressed in. The shell calls it for every ask that passes through it, so a page never does.

- A failure that owes help offers an agent by default, and "Report a bug" only where no agent can be asked or the ask was refused. `FailureRemedies` draws "Ask an agent to fix this" for such a failure, "Report a bug" in its place under `isAgentWithheld` (the ask would go through what failed) where Imbue Studio opens a bug report, nothing on a page no shell frames, and nothing for a failure that owes none. `Toasts` draws "Ask an agent to fix this" on a lasting toast that owes help while the page passes `onAskAgent` (`askAgentFromToasts(connection)` for a framed page), reading "Asking an agent…" until the ask settles (the ask is the toast's `agentRequest`: its message and details, or what the caller named in their place, such as an instruction), and "Report a bug" in its place while it passes only `onReportBug` or the toast was shown with `isAgentWithheld`.

- `FailureState` is the in-page failure state every app shows for a render that failed: one sentence, its "See details", the surface's own way out (`action`: "Try again", "Start", "Reload") and `FailureRemedies`. Page-sized it is the sibling of `emptyState`, centred in the space it fills; `inline: true` is the same inside a section, a sidebar or a dialog, left-aligned at caption size, its buttons stacking full width with their words wrapping in a container under 280px wide; `fillsWindow: true` makes it the whole page, as tall as the window and centred in it; `onInverse: true` draws it on a dark cover, in the inverse colours with `ghost-inverse` remedies. A page without Mithril draws the same with the app contract's `mountFailureState(root, connection, {failure, request?, askLabel?, action?, inline?, fillsWindow?, isAgentWithheld?, onInverse?})`, which the page kit styles (its new `.failure-state`, `.failure-state--window`, `.failure-state--inverse` and `.see-details` rules; its See details draws the library's chevron, not the browser's marker).

- The README states where a failure is told: a failed action toasts, a failed render shows the failure state, validation stays under its field, and apps build no error components of their own.

- The buttons' words (`ASK_AGENT_TO_FIX_LABEL`, `ASKING_AN_AGENT_LABEL`, `DRAFT_ASK_LABEL`, `REPORT_A_BUG_LABEL`) live in the app contract, which now bundles the icon set, so its plain-DOM "Report a bug" draws the bug icon too.

Failure surfaces weigh their buttons one way: the first is primary and the rest secondary, and none is bare text. Toasts gain a hairline edge so they read over a dark surface.

- Two new `Button` variants for a dark surface, where the workspace colour may not read: `primary-inverse` (a light fill in the inverse surface's text colour) and `secondary-inverse` (an edge in its subtle text colour), each with its focus ring in the inverse text colour. The page kit draws them as `data-variant="primary-inverse"` and `"secondary-inverse"`.

- `FailureState` and the app contract's `mountFailureState` make their first button primary and the rest secondary: the surface's own way out ("Try again", "Start") leads where there is one, else the remedy ("Ask an agent to fix this", "Report a bug") does. With `onInverse` they take the dark pair, `primary-inverse` and `secondary-inverse`, instead of the secondary way out and `ghost-inverse` remedies.

- `FailureState` and `mountFailureState` take `moreActions`, further ways out of the surface's own ("Switch provider", "Remove this chat"), drawn after `action` and before the remedies in the same row, so a surface with several needs no second row of its own.

- A lasting toast's first button is `primary-inverse` and the rest `secondary-inverse`, in place of `ghost-inverse` buttons; its close stays the bare `ghost-inverse` icon.

- The app contract exports `failureButtonVariant(isFirst, isOnInverse)`, the rule these surfaces share, for a surface that draws its own failure buttons.

- Every toast, a floating `neutral-bold` banner from `bannerClass` (`Toasts`' and the chat's drop label) and the page kit's `.toast`, has a 1px edge in `content-inverse-subtle` beside its shadow, so it stands off a dark surface under it (the Screen's cover), where the shadow does not show.

`describeRequestErrorKind` recognises the chat app's `account_signed_out` and `chat_gone` send refusals, so the composer can withhold Retry and Restart for a signed-out account or a deleted chat.
