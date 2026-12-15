The integration test for the browser launch path starts a fresh service life with no saved browsers, so a browser an earlier test in the module left behind (stopped, remembering its tabs) no longer lands its tab in this test's checkpoint when CI runs the tests in a different order.

The live integration tests are marked flaky (MIND-957): whichever runs first in a CI sandbox starts the stack, and neko can fail to bind its fixed media port 59000 when another process in the sandbox holds it.

The Screen says what happened in plain words when it cannot run, with the service's own text behind "See details", instead of showing internal reasons like "screen-neko exited unexpectedly" on the window. Each failure is the workspace's shared in-page failure state, drawn on the Screen's dark cover.

- While the Screen is first installed it says "The Screen is still being set up in this workspace." and starts on its own once ready. If the install failed in this boot, it says "The Screen couldn't be set up in this workspace. Setup runs again the next time the workspace starts." with "Ask an agent to fix this", carrying the install step's exit code and error output; before, it said "Installing the screen" forever.

- A stopped Screen says why: "The Screen was stopped." (with Start) after Quit; "The Screen stopped unexpectedly." (with Start and "Ask an agent to fix this") after a crash; that the workspace ran low on memory, so the Screen was stopped, (with Start and an agent) when the memory guard ended it (waiting a moment for the guard's record, which can land after the stop is noticed); and "The Screen couldn't start." (with Try again and an agent) when its start failed.

- A Start or Try again the service refuses, or that nothing answers, raises a toast that stays until dismissed, with the reason behind "See details" and "Ask an agent to fix this" when the refusal owes help; before, it went only to the console. The window keeps what it showed.

- A viewer that could not load the Screen's state says so on the window (before, the failure went only to the console): "The Screen couldn't load. The workspace didn't answer." when nothing answered, "The Screen couldn't load." (with an agent) when the service failed for no reason it gave, and a Try again that loads it again. Until a state arrives, the viewer no longer shows the agent's "Take control" dim or the strip's Take control and Give control back buttons.

- Opening Browser or a link while the browser is still being set up, after its setup failed, with too many browsers open, or when the Screen's window could not be shown, now shows a sentence of ours on the desktop, with the reason behind "See details". The desktop offers "Ask an agent to fix this" for the ones where something is wrong (the setup failed, a page or link couldn't be opened, the window couldn't be shown) and none for the ones that explain an ordinary state (still being set up, not ready yet, too many browsers open, a start page that isn't a web address).

- "Ask an agent to fix this" appears only inside the workspace's desktop and sends what failed and the details to the chat about the Screen, opened beside the window; it reads "Asking an agent…" until the chat opens, and the desktop tells an ask that could not be sent. Where no agent can be asked but Imbue Studio can open its bug report, "Report a bug" stands in its place.

- The test suite declares `app-manifest[testing]` (pytest and playwright for the shared shell stand-in helpers) in its dev dependencies.
