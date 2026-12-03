A workspace framed by the hosted web client is shown as the account the page shows. The frame's session cookie is kept in one partition for every account the browser signs in to there, so after switching accounts the workspace went on treating the visitor as the account before (the owner, for one's own workspace shared with the other).

- The web client names its account on every address it loads in a frame (`imbue_expected_user_id`). `/_auth/verify` sends a page load whose session is anyone else's, or nobody's, through the broker again, passing the account on as `expected_user_id`, and sends one whose session is that account's on to the same address without the parameter.

- The parameter admits nothing: the address the page lands on is verified like any other, and a request that is not a page load ignores it.

- `/_health` answers a browser holding a session whose it is (`user_id`), which the web client compares with its own account before signing a workspace in again.
