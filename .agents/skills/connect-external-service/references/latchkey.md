# Latchkey: the user's connected accounts (rows 1 to 4)

Latchkey is a CLI tool that automatically injects credentials into curl commands.
Credentials are managed on the outside by the Imbue Studio app: sending a permission
request also triggers a login flow if necessary. No credential ever enters this
workspace; the gateway attaches it to the request.

## Contents

- Services latchkey already knows (row 1)
- Custom services (rows 2 to 4)
- When the gateway is unreachable
- Proxying requests through the user's desktop
- Notes

## Services latchkey already knows (row 1)

- **Use `latchkey curl`** instead of regular `curl` for supported services. Pass
  through all regular curl arguments; latchkey is a transparent wrapper.
- **`latchkey services list`** names the services latchkey already knows.
- **`latchkey services info <service_name>`** gives a service's auth options,
  credential status, API docs links and special requirements.
- **Submit a permission request** (below) when `latchkey curl` fails with a
  latchkey permission error. One request per tool call, on its own, output
  untouched.

### Make an authenticated curl request

```bash
latchkey curl [curl arguments]
```

Creating a Slack channel (notice that no `Authorization` header is present):

```bash
latchkey curl -X POST 'https://slack.com/api/conversations.create' \
  -H 'Content-Type: application/json' \
  -d '{"name":"my-channel"}'
```

Getting Discord user info:

```bash
latchkey curl 'https://discord.com/api/v10/users/@me'
```

### Interpreting latchkey permission errors

When `latchkey curl` comes back with a response like `{"error": "..."}`, it could
be a genuine error from the upstream API endpoint, but it could also be that
latchkey has not granted you permission to access the service. Inspect the error
**text** (not the status code or exit code) to decide which type of permission
request to send.

| Error latchkey returned | What it means | What to send |
| --- | --- | --- |
| `No service matches URL: <url>` | Latchkey has no service for this domain at all | `type: "custom-service"` (rows 2 to 4), if the service is workable there; else the other rows |
| `No credentials found for <service>.` | The service exists; it is not connected yet | `type: "predefined"` |
| `Request not permitted by the user.` | The service exists and is connected; you lack the permission | `type: "predefined"` |

### Ask for user permission

When there are no valid credentials for the given service, or requests come back
with "request not permitted by the user", ask the user for permission. Requests
are sent to latchkey via the reserved `latchkey-self.invalid` host:

```bash
# 1. Retrieve the list of available permissions if necessary.
latchkey curl http://latchkey-self.invalid/permissions/available/discord

# 2. Retrieve the list of your existing permissions if necessary.
latchkey curl http://latchkey-self.invalid/permissions/self | jq .rules

# 3. Ask for the missing permissions.
# This one must go in a tool call of its own, with nothing else in it and its output untouched.
latchkey curl -XPOST http://latchkey-self.invalid/permission-requests \
  -H 'Content-Type: application/json' -H 'X-Latchkey-Device: *' \
  -d '{"agent_id": "'"${MINDS_CHAT_ID:-$MNGR_AGENT_ID}"'", "type": "predefined", "payload": {"scope": "discord-api", "permissions": ["discord-read-all"]}, "rationale": "I'"'"'d like to access your Discord account to read server and channel information so I can help you summarize conversations."}'
```

The body must be a JSON object with exactly four fields: `agent_id` (the chat the
request belongs to: use `${MINDS_CHAT_ID:-$MNGR_AGENT_ID}`, since the chat app
sets `MINDS_CHAT_ID` on every agent it creates and an agent created any other way
is its own chat), `type` (`"predefined"`), `payload`, and `rationale`.

`payload` must be an object with at least two fields: `scope` (string) and
`permissions` (array of strings). `scope` needs to be one of the scopes in the
response to the `/permissions/available/<service_name>` call. For a specific
account, add the optional third field `account` (a string), for example
`"payload": {"scope": ..., "permissions": ..., "account": "bob@example.com"}`.

When not sure (and if applicable), prefer the `*-read-all` permission variants:
they are relatively safe and obvious.

After posting, wait for an automated system message saying whether the user
approved or denied the request. If the permission still does not appear on your
first call after an approval message, sleep for a few seconds and retry; the
change can take a moment to propagate. Do not ask the user to tell you when they
respond; mention that you will continue once they do if you need to wait.

Do not forget to use the `-H 'X-Latchkey-Device: *'` option, so that the request
is for every one of the user’s devices. A request is kept for the user whether
or not an Imbue Studio app is connected, and they see it the next time they
open one, so a request you filed is filed: wait for the message. The request
was kept too when the answer is an HTTP 503 or 502 that carries a
`request_id`, or an HTTP 200 whose `responses` all carry an `error` (no device
answered): do not file it again. How the header routes a request to one device or
several, and what to tell the user when no desktop is connected, is in
`.agents/shared/references/devices.md`.

### File exactly one permission request per tool call

The chat renders each request as a card the user acts on, and builds it from that
single tool call. A second request in the same call is never shown, and anything
that keeps the echoed request object out of the call's result (a redirect, a
pipe, a backgrounded call) leaves the card with no button. A guard refuses those
shapes; file another request straight after in a tool call of its own.

### Git operations on GitHub (clone / fetch / push)

The gateway natively proxies GitHub's git smart-HTTP endpoints, so plain `git`
works through latchkey too: point git at the gateway's proxy URL and pass the
gateway's auth headers (their values are already in this environment).

```bash
git -c "http.extraHeader=X-Latchkey-Gateway-Password: $LATCHKEY_GATEWAY_PASSWORD" \
    ${LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE:+-c "http.extraHeader=X-Latchkey-Gateway-Permissions-Override: $LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE"} \
    push "$LATCHKEY_GATEWAY/gateway/https://github.com/<owner>/<repo>.git" <refspec>
```

(`clone`, `fetch`, and `ls-remote` take the same proxy URL and headers.) The
GitHub credential is injected server-side; no token enters the container. This is
gated by the `github-git` scope: `github-git-read` covers clone and fetch,
`github-git-write` covers push. Request them like any other permission. Only
`https://github.com/<owner>/<repo>[.git]` URLs are supported; prefer one-shot `-c`
options over persisting the gateway URL or headers into git config.

### Reading from GitHub's REST API

A GitHub read permission covers a set of paths, and its name does not always
say which. Ask for the one that covers the request you are about to make
(scope `github-rest-api`):

| To | Request | Permission |
| --- | --- | --- |
| list the user's own repositories | `GET /user/repos` | `github-read-user` |
| read a repository you can name | `GET /repos/<owner>/<repo>/...` | `github-read-repos` |
| list another account's repositories | `GET /users/<name>/repos` | `github-read-all` |

`github-read-repos` does not cover either list. Cloning or fetching is not the
REST API: it is `github-git-read` under the scope `github-git`, above.

### GitHub connection options

- By default, the user gets a broadly-scoped PAT.
- Under `Advanced`, in the UI, they can choose to use a GitHub
App-based flow with more customization. They might need to
manually install the app afterwards: https://github.com/apps/imbue-studio.
- The user can also connect GitHub with an arbitrary manually obtained token instead: in the
Permissions tab's "Add connection", the small arrow beside GitHub's Connect or Add account button opens the "Advanced:" section.

If you don't see the expected data, check the credentials and
tell the user to install and configure the GitHub App if
necessary. You can invoke `latchkey services info github --offline`
to verify the credential type; a GitHub App would be shown as
type "oauth".

### Using multiple accounts

Credentials can be associated with a specific account, and a service can hold
more than one. To add one, send a permission request with an `account` in the
payload; approving it prompts the user to sign in. Double-check the resulting
account; it may differ from the one you requested.

Alternatively, the user can add one from the Permissions tab of this workspace's
options in the Imbue Studio app (the key icon in the tabs along the top): "Add connection"
lists the services that already have an account here under "Add another
account", and the ones that do not under "Connect a new service". When
applicable, always prefer sending a permission request over this option.

Reference an account in curl calls with `latchkey --account alice@example.com
curl ...` (the `--account` option goes right after `latchkey`). The existing
accounts are the keys of the credential dictionary in `latchkey services info`;
an empty string means "unknown account".

### Expired or invalid credentials

Two ways to trigger a new login: re-send the permission request (when there is a
single account for the service), or have the user reconnect the account from the
Permissions tab ("Add connection", then "Add another account" for that service;
tell them to do that when more than one account is configured).

## Custom services (rows 2 to 4)

A **custom service** is a connection to one domain latchkey does not support
out of the box. The user approves it in the Imbue Studio app, pastes the
credential into the approval window (or signs in through a browser latchkey
drives), and the gateway injects it into every `latchkey curl` to that domain.
The value never enters this workspace.

Before you decide to go down this route: you do not need a connection to make
requests to URLs that require no credentials; latchkey is not necessary at all.
And a custom service covers only what the gateway can inject: a request header,
a cookie or token captured from a browser sign-in, or the OAuth token of a
remote MCP server. A key that goes in the query string or a signature scheme is
not one of them (row 5). A documented API that needs a registered OAuth app is
not one either, but that does not rule the service out: its website's own
sign-in may be (row 4, "Signing in instead of a key" below), and so may its own
MCP server (row 2, `references/mcp.md`).

This asks the user to create a connection to one domain and let this workspace
use it:

```bash
# This one must go in a tool call of its own, with nothing else in it and its output untouched.
latchkey curl -XPOST http://latchkey-self.invalid/permission-requests \
  -H 'Content-Type: application/json' -H 'X-Latchkey-Device: *' \
  -d '{"agent_id": "'"${MINDS_CHAT_ID:-$MNGR_AGENT_ID}"'", "type": "custom-service", "payload": {"domain": "api.example.com", "scheme": "https"}, "rationale": "I'"'"'d like to reach the Example widget API to look up the part numbers you asked about."}'
```

- `domain` must be ASCII; encode non-ASCII ones with punycode.
- `scheme` must be one of `"https"` and `"http"`.

By default the user is asked to paste a token during approval, and latchkey
attaches it as an `Authorization: Bearer <token>` header. A service that takes
its key in another header names it with `payload.header`, a header line with
`{token}` where the value goes; the approval window shows the user the header the
value will be sent as:

```bash
  -d '{... "payload": {"domain": "api.example.com", "scheme": "https", "header": "X-Api-Key: {token}"}}'
```

`header` cannot be `Host` or an `X-Latchkey-*` header, and cannot be combined
with `login` (a login flow supplies its own credential shape).

Whenever the user will paste a key, also say where it comes from in
`payload.credential_instructions`: the approval window covers the chat, so
directions you gave there are out of sight while the user fills it in. The
window shows the text beside the key input, as plain text (no links or
formatting), at most 500 characters: the menu path to the key and which scopes
or permissions to tick. It cannot be combined with `login` either.

```bash
  -d '{... "payload": {"domain": "api.clickup.com", "scheme": "https", "header": "Authorization: {token}", "credential_instructions": "In ClickUp, click your avatar (bottom left), then Settings > Apps. Under API Token click Generate and copy the token (it starts with pk_)."}}'
```

### Signing in instead of a key (row 4)

When no key works, or the documented API cannot do the task, the service's own
website may still be reachable: its pages load their data from endpoints the
user's sign-in authorises, and those endpoints are fair game. Add a `login`
object and approving the request opens a sign-in window; latchkey captures the
credential the site sets and the gateway sends it with every `latchkey curl` to
the domain:

```bash
  -d '{... "payload": {"domain": "www.example.com", "scheme": "https", "login": {"url": "https://www.example.com/login", "flow": "cookie-capture", "flow_params": {"cookieKeys": ["session"]}}}}'
```

The sign-in window is a browser on the user's computer, not a browser in this
workspace. It may not share the saved sign-ins of the browser the user usually
works in, so be ready for the user to have to sign in from scratch.

Pick the flow from how the site authenticates its own requests. Find the
endpoints from public write-ups of the site's API, or by loading its pages in a
fleet browser and listing what they fetched (`playwright-cli eval "() =>
performance.getEntriesByType('resource').map(e => e.name)"`).

- **`cookie-capture`** when the endpoints accept the session cookie alone. The
  flow sees a cookie only when a `Set-Cookie` response header sets it during
  sign-in; a session cookie marked `HttpOnly` always is, since a page script
  cannot set one. Name the cookies in `cookieKeys`.
- **`token-capture`** when the page calls the API with a bearer token it
  fetches from an endpoint of its own (`tokenUrl`, with the token at
  `tokenField`). The token expires and cannot be refreshed, so the user signs
  in again now and then; say so.
- **`mcp`** when the service's own hosted MCP server is the thing to
  connect (row 2, not this row): latchkey registers an OAuth client with the
  server, sends the user through its consent page, and refreshes the token
  itself. `references/mcp.md` has the request and how to call the server.
- **Neither** when every request also needs a value the page computes, such as
  a CSRF header that must echo a cookie: row 4 is out, go on to row 5.

Only use the `cookie-capture` and `token-capture` flows when you are fairly sure
they will work for the site. When the cookie or token does not actually appear
during sign-in, the user may be left with an open browser window, not knowing
what to do next.

`latchkey curl` requests are sent by the gateway, which runs on the user's
computer for a workspace there and on the workspace's server for a cloud one.
A plain `curl` from this workspace therefore tests neither the credential nor
the network the gateway sends from. A site with heavy bot protection may still
refuse the gateway's requests; name that as the risk, try the row, and move to
the next one when `latchkey curl` actually comes back refused.

`login.url`, `login.flow` and `login.flow_params` are the same as the
`--login-url`, `--login-flow` and `--login-flow-params` flags documented in
`latchkey services register --help` (run it to see each flow's parameters), but
use this API rather than the `latchkey services register` CLI directly. All three
are required inside `login`: a flow needs a login URL and its parameters (for
`mcp`, the login URL is the OAuth authorization endpoint). The parameters are
checked against the flow's schema, so an unknown key is refused. For
`cookie-capture` and `token-capture`, every URL (`url`, `cookieUrl`,
`tokenUrl`) must be on `domain`, a subdomain of it, or a parent domain of it. A
sibling (`accounts.example.com` for `api.example.com`) is refused. The `mcp`
flow has its own rules; see `references/mcp.md`, "The `mcp` login flow".

## When the gateway is unreachable

Every command above is routed through the latchkey gateway at
`$LATCHKEY_GATEWAY`. If it cannot be reached, treat it as a transient outage; it
usually helps if the user restarts the Imbue Studio app.

## Proxying requests through the user's desktop

When needed (e.g. when remote services reject requests because they
originate from a datacenter), `latchkey curl` calls can be routed
through the user's desktop. This happens automatically once the user
enables desktop proxying in the settings of the relevant connector.

You can also explicitly ask the user to enable it by setting the
optional `proxy` parameter to `true` when creating a permission
request (by POSTing to `/permission-requests` as described above).
Once the user approves the request, the necessary permissions and
proxy rules are set up so that traffic flows through the user's
desktop whenever possible.

## Notes

- All curl arguments are passed through unchanged; return code, stdout and
  stderr come back from curl.
- A request whose body is larger than the gateway reads is answered an HTTP 413
  with `Request body too large`, and sending it again fails the same way. The
  gateway of a workspace that runs on a machine in the cloud (Imbue Cloud, or a
  VM in the user's own cloud account, and not a Modal sandbox) reads tens of
  megabytes at most, so send a larger upload as several requests where the
  service offers that (a resumable upload, or one sent part by part), and
  otherwise tell the user. A response has no such limit.
- Unless the user explicitly asks about latchkey, do not mention latchkey or
  any of the underlying technical details: latchkey is an implementation
  detail. Unless they show otherwise, assume the user is non-technical. Do not
  ask the user to run latchkey commands.
- Do not call `latchkey auth` commands yourself. The Imbue Studio app runs them on the
  user's computer as part of approving a permission request; for services with no
  browser auth, it provides the form the user pastes a credential into.
