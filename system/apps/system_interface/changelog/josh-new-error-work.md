Failure toasts on the workspace desktop say what failed in plain words, keep the details behind "See details", and stay up when nothing on screen would retry them.

- Each failure says whether its toast stays: a failure whose retry is the control just pressed (closing a window, moving or removing a shortcut, a link) leaves a plain note that goes after five seconds, with its status and the server's own text behind "See details" (opening them keeps the note up); a launch, a failed startup read, a quit and a page's own move leave a toast that stays until dismissed, with a close control and a collapsed "See details" holding the status and the server's own text. A failed startup read's toast also goes once a later read of the desktops succeeds. A failure that owes the person help always stays, wherever it happened. The same toast twice replaces the first, and at most three lasting toasts stay on screen.

- A failed launch names the app by its display name: an app's refusal reads "Docs couldn't open that.", and an app that could not answer reads "Docs couldn't open that. Try again.", with the app's reason behind "See details"; an app's own sentence for people is shown as written, however long. The shell now passes the app's reason on for any status and writes no sentence of its own. A text sent from the launcher's field that no app took before its time ran out is told the same way, once. A window that could not open, and an app that could not quit, name the app by its display name too.

- Failures no longer read "Could not close the window: <the shell's reason>": the reason goes behind "See details", and a request that got no answer says so on its own.

- A preview shell's refusal ("This is a preview of a proposed change; it cannot change the live workspace.") is sent as a sentence for people and marked routine (ordinary operation the sentence fully explains), so a screen that words failures shows it as written and offers no help with it.

A failure toast on the workspace desktop that owes the person help (anything but a request nothing answered, a refusal with only a reason, or one the app called routine) offers "Report a bug", with the bug icon, where the desktop app opens its bug report.

- "Report a bug" is decided as the toast draws, so a toast shown before the desktop app said it opens one (a failed startup read) gains the button once it does, and the report it opens carries the toast's sentence and details. Pressing it leaves the toast up.

- App pages can offer "Report a bug" too: the shell tells each page in its handshake whether the desktop app opens its bug report, tells pages already open again when the desktop app says so after they loaded, and opens the bug report when a page asks with `shell:report-bug`, attaching the failure the page sent (or nothing, for a payload that holds none).

- Only built-in apps (`system = true` in their `app.toml`) offer it: a user's own app's faults are not Imbue's bugs, so its pages are told they cannot report one, a `shell:report-bug` they send is ignored, and a toast about a launch the app refused or could not answer offers none (it still stays up).

A page's "Ask an agent to fix this" (`shell:ask-agent`) is sent to the chat about the app it was pressed in, which opens beside the window as "Chat about this app" does.

- The shell writes the message the agent reads, for every ask: `/assist`, then the app and window the ask was pressed in ("This is about the Files app (`files`, window `<id>`)."), then the page's task, so the agent runs the workspace's assist flow and knows where the failure was shown. It runs the first launch path that declares `app_params` and a `text_param` (Chat's `app-chat`, the path "Chat about this app" runs) with the window's app and its display name, and that message in the `text_param`. From an internal app's window, where no app declares such a path, or for a page that asks for the main chat (`delivery: "main-chat"`), it runs the launcher's primary text action with it. `delivery: "draft"` leaves it unsent in a chat's message box, which a refused ask offers.

- The shell answers the page with `shell:ask-agent-result` once the chat's window opened, or with the failure (the fallback sentence if the launch threw), and toasts a refused ask itself, the one place it is told: one that owes help stays, with "Draft it in a chat" (the same ask left unsent in a chat's message box) and "Report a bug", and keeps what the agent was asked under its details, so the bug report files the page's failure with the ask's.

- Every handshake carries a `shellId` made once per load of the shell, so a page tells a restarted shell from a re-sent greeting.

- A page's `shell:start-with-text` is answered the same way, with `shell:start-with-text-result`, and its failure is toasted.

The theme gallery draws the two new dark-surface button variants, `primary-inverse` and `secondary-inverse`, on a dark swatch beside `ghost-inverse`, so a theme's look for them can be checked.

The workspace desktop says what failed in its own words, names apps as people know them, and offers the next step.

- A failed action (a launch, a close, a shortcut move, a dialog's Save or a wallpaper pick, a change to the keyboard shortcuts, a press on the update notice) is a toast naming what failed ("Docs couldn't be opened.", "The wallpaper couldn't be saved."), the shell's reason behind "See details". A failure with no reason of its own offers Try again where pressing again could help, and says "Try again." in its sentence only where nothing on screen does (the launcher, whose Enter sends again); a toast raised while its dialog is still open offers none, the dialog's own Save (or, in the wallpaper chooser, its tiles) being there, and a refused ask says nothing of trying again. Nothing is drawn in the dialog. The resource gauge's out-of-range level stays under its field. Apps are named by their display name everywhere.

- A failed render shows the shared in-page failure state in its place: a window whose app couldn't be found (with Close window), the keyboard shortcuts, avatar designs, wallpapers or themes that couldn't be read (in their dialogs, where a failed wallpaper read showed only the default and a failed theme read stayed on "Loading themes…"), and the theme gallery page (each with Try again).

- An agent by default: every failure that owes the person help (one the server did not explain, or wrote a sentence about without calling it routine), and every refusal that leaves the person stuck, offers "Ask an agent to fix this". It goes to the chat about the app when the failure is the app's, else to the main chat, worded as Imbue Studio telling the agent what the user was shown. No help is owed for a stale view the desktop fixes itself, for the last desktop's delete, or for a request nothing answered. "Report a bug" stands in for the agent only where none can be asked (the ask would go through Chat itself, or no app takes one), and never for a launch a user's own app refused or could not answer.

- Every ask the shell sends ("finish it", "free up space", "fix this") is one task: what the person was shown, the details, and what to do. A full disk's "Ask an agent to free up space" goes to the main chat.

- The shell's refusals carry a sentence for people (`user_facing_message`, with `routine` where the refusal owes no help) and a `kind` where the desktop words them. An app the workspace has no record of "couldn't be found in this workspace, so nothing was opened.", with "Remove shortcut" when a shortcut ran it. A request on a desktop another window deleted moves the window off it and says so ("... You're now on “Home”."). A change that could not be saved names what was not saved ("The wallpaper couldn't be saved."), a full disk saying it is out of space and offering an agent to free up space: the shell still answers a full disk with the workspace's disk-full status and line, and carries its own sentence and `kind` beside them.

- Shortcuts keep what their app and launch path were called (`shortcut_names.json`), so one whose app is gone is named rather than shown by its internal name.

- Once an app has taken a launch, a failed write of where its window is does not fail it: the window shows the page and a note says its position couldn't be saved. When no window could be opened for it, the toast says "Couldn't open “Build log”.", or, for a message or text that reached the app, "Your message was sent to Chat, but its window couldn't be opened.", with an agent and no Try again.

- An app's refused launch may say when to ask again (`retry_advice`: `now`, or `soon` while it starts), which the shell's launch route passes on beside the app's sentence: the desktop offers Try again where it can (the phone's start sheet) and adds "Try again." or "Try again in a few seconds." where nothing on screen asks again (the launcher, whose Enter sends again).

- The launcher keeps a typed message until the app has taken it (asking again for up to a minute while no app has), and lets it go once taken, its window opened or not; a failure is toasted, Enter in the field being its Try again, with "Open Chat" where Chat itself refused it. The phone's start sheet keeps an unsent message for its next opening.

- Until the startup reads answer, the page shows a spinner; while one goes unanswered and is tried again (on a timer of 2 to 15 seconds, and on every reconnect), "The workspace is not responding right now. Trying again…" under it, with Report a bug after about a minute.

- Pressed, each "Ask an agent to ..." button reads "Asking an agent…" until the chat is up, and a toast whose ask reached the chat goes; a refused ask leaves its toast up and is toasted with "Draft it in a chat" beside "Report a bug".

- Delete is withheld from the only desktop, saying why. A replaced desktop's notice names it in the title alone. The update notice says how long ago the update was, names what a rollback restarts, and, after a rollback that left the restart to an agent, offers an agent to finish it (primary, ahead of Close) with the command behind "See details".

The test suite declares `app-manifest[testing]`, the pytest and playwright that `app_manifest.testing` now imports, in its dev dependencies.
