A GitHub sign-in from the web client waits for the Imbue Studio GitHub app to be installed, as a sign-in from the desktop app does. It needs an mngr pin whose `imbue-mngr-latchkey` signs GitHub in by authorizing that app and has `imbue.mngr_latchkey.github_app`, and the latchkey that pin requires; the sandbox's sign-in itself is unchanged and still runs in the browser latchkey drives on the Screen.

- Once the sign-in has stored a GitHub account of the app's tokens, the sign-in program reads the account's installations. With none, it shows `https://github.com/apps/imbue-studio` on the Screen and reads them again until one is there, and the sign-in stays `RUNNING`.

- An app that is not installed in time fails the sign-in with a `detail` naming the account and the app's page, and the account is removed from the sandbox's store, so `GET /result` never hands it out and a retry in the same sandbox works. A cancel during the wait ends the sign-in as `CANCELLED` and removes the account too.

- The wait ends thirty seconds before the session's ten minutes, counted from the sign-in program's start, or before the claim's end where that comes first (the program reads the claim file for it, `--claim-file`).

- The app's page is shown by a new node script, `open_screen_page.mjs`, in the sandbox's sign-in browser with the browser state the sign-in just wrote, so the owner is still signed in to GitHub. The image build checks that the image's latchkey has the two modules the script loads.
