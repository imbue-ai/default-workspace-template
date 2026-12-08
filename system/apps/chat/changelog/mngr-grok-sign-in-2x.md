The provider chooser offers Grok, on Grok Build. Its sign-in runs `grok login` on a new account folder with grok's sign-in menu pinned off, shows the Cursor sign-in page grok prints, and waits while that page is approved from any device, with nothing to type back (a new `url_then_wait` sign-in shape). grok's own "Signed in" or "Sign-in failed" line decides the outcome, and `grok whoami` decides when the line is reworded. The run leaves out the server's own `XAI_API_KEY`, `GROK_*` and `CURSOR_*` variables.

Grok is a registered harness: a grok chat reads mngr's transcript, holds messages sent during a turn, and stops and sends-now through mngr. It is bound to its account by `GROK_AUTH_PATH=<account>/auth.json` in its env file and in the workspace's create defaults, and switching it to another grok account hands it to a new agent. `/login` and `/logout` open the provider chooser. The grok commands that keep the chat's next message from reaching the agent's conversation, change grok's permission or input mode, end its session or reach outside the workspace are declined with a notice.

A sign-in in flight ends with the page it was started from: a page that closes, reloads or leaves sends its abandonment as it goes, so the sign-in's CLI and its new account folder go at once rather than at the 15-minute sign-in deadline.

A chat whose first turn ends inside its agent's create, as one on a refused credential does, reads idle once the create returns instead of working until its agent next changes state.

A grok chat gets suggested replies and a generated name: the chat app asks `grok -p`, with no tools and for one turn, on the chat's account and its default model, from a grok home that holds a copy of the account's config and goes with the call.
