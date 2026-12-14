The workspace desktop says what failed in its own words, names apps as people know them, and offers the next step.

- A failed action (a launch, a close, a shortcut move, a dialog's Save, a change to the keyboard shortcuts, a press on the update notice) is a toast naming what failed ("Docs couldn't be opened.", "The wallpaper couldn't be saved."), the shell's reason behind "See details". A failure with no reason of its own ends "Try again." and offers Try again where pressing again could help; a toast raised while its dialog is still open offers none, the dialog's own Save being there. Nothing is drawn in the dialog. The resource gauge's out-of-range level stays under its field. Apps are named by their display name everywhere.

- A failed render shows the shared in-page failure state in its place: a window whose app couldn't be found (with Close window), the keyboard shortcuts, avatar designs, wallpapers or themes that couldn't be read (in their dialogs, where a failed wallpaper read showed only the default and a failed theme read stayed on "Loading themes…"), and the theme gallery page (each with Try again).

- An agent by default: every failure that owes the person help (one the server did not explain, or wrote a sentence about without calling it routine), and every refusal that leaves the person stuck, offers "Ask an agent to fix this". It goes to the chat about the app when the failure is the app's, else to the main chat, worded as Imbue Studio telling the agent what the user was shown. No help is owed for a stale view the desktop fixes itself, for the last desktop's delete, or for a request nothing answered. "Report a bug" stands in for the agent only where none can be asked (the ask would go through Chat itself, or no app takes one), and never for a launch a user's own app refused or could not answer.

- Every ask the shell sends ("finish it", "free up space", "fix this") is one task: what the person was shown, the details, and what to do. A full disk's "Ask an agent to free up space" goes to the main chat.

- The shell's refusals carry a sentence for people (`user_facing_message`, with `routine` where the refusal owes no help) and a `kind` where the desktop words them. An app the workspace has no record of "couldn't be found in this workspace, so nothing was opened.", with "Remove shortcut" when a shortcut ran it. A request on a desktop another window deleted moves the window off it and says so ("... You're now on “Home”."). A change that could not be saved names what was not saved ("The wallpaper couldn't be saved."), a full disk saying it is out of space and offering an agent to free up space: the shell still answers a full disk with the workspace's disk-full status and line, and carries its own sentence and `kind` beside them.

- Shortcuts keep what their app and launch path were called (`shortcut_names.json`), so one whose app is gone is named rather than shown by its internal name.

- Once an app has taken a launch, a failed write of where its window is does not fail it: the window shows the page and a note says its position couldn't be saved. When no window could be opened for it, the toast says "Couldn't open “Build log”.", or, for a message or text that reached the app, "Your message was sent to Chat, but its window couldn't be opened.", with an agent and no Try again.

- The launcher keeps a typed message until the app has taken it (asking again for up to a minute while no app has), and lets it go once taken, its window opened or not; a failure is toasted, Enter in the field being its Try again, with "Open Chat" where Chat itself refused it. The phone's start sheet keeps an unsent message for its next opening.

- Until the startup reads answer, the page shows a spinner; while one goes unanswered and is tried again (on a timer of 2 to 15 seconds, and on every reconnect), "The workspace is not responding right now. Trying again…" under it, with Report a bug after about a minute.

- Pressed, each "Ask an agent to ..." button reads "Asking an agent…" until the chat is up, and a toast whose ask reached the chat goes; a refused ask leaves its toast up and is toasted with "Draft it in a chat" beside "Report a bug".

- Delete is withheld from the only desktop, saying why. A replaced desktop's notice names it in the title alone. The update notice says how long ago the update was, names what a rollback restarts, and, after a rollback that left the restart to an agent, offers an agent to finish it with the command behind "See details".
