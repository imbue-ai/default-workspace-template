# share-gateway

The in-workspace sharing stack for the self-hosted relay design: when this
workspace is shared, TLS terminates *here* (never at the relay), every request
is authorized against the owner's grants file, and an outbound frp tunnel
carries the encrypted bytes to the region's relay.

## How it works

The supervisord program `share-gateway` runs `share_gateway.runner`, which
watches `data/.secrets/share.env`. The file is written when sharing is turned
on for the workspace and removed when it is turned off: by the Imbue Studio
desktop app, and by the connector for a machine no desktop has adopted (when
it claims the machine for a workspace created from the web, and whenever its
route that enables sharing runs). While the materials are present it keeps
three things running:

1. **The gateway HTTP service** (Flask, `127.0.0.1:8791`): caddy's
   `forward_auth` backend. `/_auth/verify` checks the session cookie (set as
   two copies of one signed value: `imbue_machine_session`, `SameSite=Lax`,
   for top-level visits, and `imbue_machine_session_partitioned`,
   `SameSite=None` with the CHIPS `Partitioned` attribute, for the hosted
   chrome's cross-site iframe -- either copy opens the session), re-reads
   `data/.secrets/share_grants.toml` on every request
   (revocation is instant; a malformed file fails closed), enforces the Origin
   policy (WebSocket upgrades need a workspace Origin; non-GETs reject a
   foreign one), strips the session cookie from what the service sees, and
   hands the service the verified identity (see "Request identity"). Visitors
   without a session are redirected to the accounts broker and come back to
   `/_auth/callback`, which verifies the broker's 60-second RS256 handoff
   token (JWKS, audience, nonce, single-use jti) and sets the
   workspace-domain session cookie (30 days). The broker's keys are fetched
   as the stack starts, so the first login does not wait on that fetch; one
   that fails is left to the first login. What a failed callback shows is
   described under "Login outcomes".
2. **caddy** (`127.0.0.1:8443`): terminates the share's real TLS with the
   cert/key under `data/.secrets/share_tls/` and routes by Host -- the bare
   workspace domain to `system_interface`, `<service>.<domain>` to that
   registered service's local backend (from `data/.state/apps.toml`; the
   Caddyfile re-renders and hot-reloads when the registry changes), and a
   registered service whose route caddy has not loaded yet (a registration
   not picked up yet, or a reload caddy refused) to a "Starting up..." page.
   The gateway, caddy and the relays share one read of the registry: a
   registry that cannot be read or parsed keeps the last good read, and until
   there has been one every address gets "This page isn't available right
   now" (503) with a "Try again" button.
   A registered service whose backend caddy cannot reach (crashed, stopped
   and not yet parked by the shell, released by the shell and not yet bound
   by the app, or timing out: any 5xx caddy raises) gets a separate
   not-responding page instead; a refused connection is first tried again
   for three seconds, so a request that arrives while an app is still binding
   its port waits for it. Both pages take the methods an app's page sends
   (GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS, and the WebDAV MOVE, MKCOL
   and PROPFIND), so a page's POST to such an app gets the page too, not a
   405. Each reloads every 3 seconds with
   a spinner while the address has gone unanswered for less than a minute,
   then stops with a "Try again" button: the route-not-loaded page says
   "This page still isn't available", the not-responding one that the page
   is not responding. For an app the shell never starts on demand (a critical
   app, a row inside a critical app's program, a row with no program, a
   non-loopback address) the not-responding page says it may need a restart.
   The owner and anyone whose grant covers the whole workspace are told to
   ask an agent in the workspace to restart the app (or, for the
   route-not-loaded page, to look into it) rather than a visitor's "Let the
   person who shared it know": caddy keeps the identity the gateway verified
   on the request it hands to its error route. They also get an "Open the
   workspace" button, when the page fills the browser tab
   (`Sec-Fetch-Dest: document`; inside one of the workspace's windows they are
   there already) and the app that is down is not the shell itself. When it
   is the shell, the workspace's agents are out of reach too, so either page
   says the workspace isn't responding, and only the owner can restart it,
   from Imbue Studio; everyone else is told that the owner may need to
   restart it. The owner is told to open it in Imbue Studio, or in the Imbue
   Studio desktop app for a workspace the web client cannot restart: one
   whose services agent's `launch_mode` label names anything but
   `IMBUE_CLOUD` (it runs on the owner's own computer or cloud account), or,
   with no label, one whose `machine` row points at this container's
   loopback. Where the web client can restart it, a page that fills the tab
   also gets an "Open Imbue Studio" button to the web client
   (`SHARE_CHROME_ORIGIN`), when the share names one. The minute is counted
   per address across all visitors and both pages, and starts over after 30
   seconds with no such request.
   Every response it sends, a service's or its own, carries the browser
   hardening headers (`Strict-Transport-Security`, `X-Content-Type-Options:
   nosniff`, `Referrer-Policy: same-origin`, and a `frame-ancestors` policy
   naming who may embed the workspace) and no `Server` header, so a service
   gets them without setting any itself; a service's own
   `Content-Security-Policy` is left in place beside the gateway's. Every
   response on the shell's origin (`system_interface`'s label), the shell's or
   caddy's own, also carries `Origin-Agent-Cluster: ?1`: a browser that honors
   it draws the shell in a process of its own, apart from the apps it frames,
   so an app that runs the browser out of graphics memory cannot leave the
   shell's taskbar and window frames undrawn. A browser decides this from the
   first document a tab loads on the origin, which can be the loading page,
   the not-responding page or a refusal of the auth step, so the shell's own
   header is not enough. It also compresses what the services serve: a plain
   `GET` of a text type (HTML, CSS, JavaScript, JSON, plain text, SVG) goes
   out zstd- or gzip-encoded, while a `HEAD`, a ranged request, an event
   stream and any already-compressed type pass through untouched.
3. **frpc, one per relay**: outbound tunnels to EVERY relay of the region
   (the multi-relay design: any relay can then serve any visitor),
   authenticated by the per-share relay token (in the client metadata; the
   connector authorizes every Login/NewProxy). Each claims exactly this
   workspace's registered service labels + the auth label. The relay set comes
   from the connector's `GET /shares/assignment` (relay-token auth), fetched
   at stack start, re-polled on the server-provided interval, and cached under
   `data/.state/share_gateway/assignment.json` so restarts work with the
   connector down; `share.env` carries no relay endpoint. Each relay comes with
   the certificate its frps serves, and that relay's frpc trusts only it
   (`transport.tls.trustedCaFile`): frpc otherwise accepts any certificate, so
   anyone on the path to the relay could read the relay token from its Login.
   A relay the connector has no certificate for gets no tunnel, and a relay
   whose certificate or endpoint changes has its frpc restarted. When no
   relay in the connector's answer has a certificate, the stack comes down
   and retries: the cache stands in only when the connector cannot be
   reached, never for a certificate it withdrew, and never when the
   connector answers that it no longer recognizes the relay token (see "When
   the stack cannot come up"). frpc
   logs a refused relay only as `session shutdown`, so on the same interval
   the runner makes its own TLS handshake to each relay's control port,
   trusting only the pinned certificate, and reports a relay that presents
   another one in the status file (below).

The TLS private key is generated in the workspace and never leaves it: the
runner sends a CSR to the connector, which completes ACME DNS-01 and returns
the chain. A web create's connector has the container make the key at the
same path while the workspace boots, so the runner writes a new key beside
its place and links it in, never over a key that is there, and makes its CSR
from the key on disk: the share's certificates are bound to one key. Key and
cert persist across unshare for a fast re-share; a daily check renews the
cert when it is within 30 days of expiry. The cookie signing
secret does not persist: unsharing deletes `data/.secrets/share_gateway_signing_key`,
so every session -- the owner's included -- stops verifying the moment the
share ends, and the next share mints a fresh secret. The secret file also
records the SHA-256 of the relay token it was minted under, and the runner
reuses a stored secret only under that same token. Every share carries a new
relay token, so a secret an unshare left behind while the runner was down
never signs the next share: it is discarded when the runner next starts
without share materials, and replaced at stack start when the runner comes
back to find the next share's materials already in place.

## The Screen's media path

While the stack is up the gateway also brokers the Screen's stream for visitors
(`docs/system/specs/screen/spec.md` section 15, `specs/turn-relay/spec.md` section 7):

- Every relay's frpc config carries a second proxy, `screen-media` of type `tcp`,
  `localIP` the workspace's own interface address, `localPort` 59000 (neko's TCP ICE mux
  inside the workspace) and `remotePort` the assignment's `media_port`, so a visitor's
  browser can dial any relay of the region at that port and reach the Screen. The local
  address is the interface's, never loopback: neko's ICE stack keys its TCP mux by the
  address a connection arrives on and gathers a candidate for the interface alone, so a
  connection spliced to loopback is accepted and then read by nothing
  (`local_address.py`). The proxy is rendered only when the assignment carries a
  `media_port` and the workspace has a routable address; a connector or a share without
  one renders none (an older connector's answer still parses, with `media_port` null and
  no `published_endpoints`).
- `GET /connect-info` on the loopback port (`127.0.0.1:8791`, beside `/_auth/*`) answers
  `{"ice_servers": [...], "candidates": [...]}` to the Screen service: as candidates the
  assignment's `published_endpoints` (the box's own ports, for a cloud workspace) plus one
  `tcp` candidate per relay address at `media_port`, each with its `guest_port`, and an
  empty `ice_servers`. It asks the connector for nothing and answers at once, which is what
  a viewer's first, direct attempt needs. caddy routes a visitor to this app only for
  `/_auth/*`, `/_agent/*` and `/_health`, so nothing here is served on a visitor-facing
  route.
- `GET /connect-info?relay=1`, which the Screen service sends only once a viewer's direct
  attempt has failed (or for a client that needed a relay last time), answers the same
  with the relay (TURN) credential as `ice_servers`. The gateway mints that credential
  then, and only then: when it holds none, or the one it holds is past half its life (it
  lives one hour), it fetches `GET /turn/ice-servers` from the connector with the relay
  token before it answers, and keeps the answer in memory only for the relay requests that
  follow. Nothing is minted when the stack starts or on a timer, so the tunnel never waits
  on a credential and a share nobody views through a relay never asks the connector for
  one. Relay requests that arrive while a mint is in flight wait for it and share its one
  answer. A mint gives the connector two seconds to connect and five to answer (it usually
  takes about one), which together stay inside the eight the Screen service waits for the
  gateway. Those are limits on each phase, not one deadline: a connector slow in every
  phase can outlast the Screen service, which then answers that viewer without relay
  servers, and the credential, once it arrives, serves the next request.
- A refusal (plan, quota, rate limit), an unreachable connector or a credential that
  arrives already expired (the workspace's clock is far ahead) leaves an empty list and
  the next attempt five minutes away, however many viewers ask meanwhile; a credential
  already held keeps being served until it expires. The share never fails over it. The
  credential and that wait belong to the share, not to its stack: a stack that is rebuilt
  keeps both, and a share with another relay token or connector starts with neither.
- There is no background refresh. A viewer hands ICE servers to its browser only when it
  builds a peer or restarts ICE, and asks the Screen service for them again each time, so
  a credential replaced while a stream runs would reach nobody; reuse stops at half life
  so that the one a viewer is handed has at least half an hour left, unless the mint that
  would replace it is refused.

## The session

The session cookie carries the visitor's identity record -- `user_id` and
`email` (verified) -- plus the `owner` flag, copied from the broker's handoff
token at login, and lasts 30 days. Nothing else is in it: profile data
(display name, profile picture) lives in the connector and is fetched on
demand by whatever renders it, so the gateway plays no part in profiles. A
cookie minted before the record carried a user id opens no session: an HTML
navigation is silently bounced through the broker again, and a fetch answers
401 until the tab next navigates. Profile claims a cookie from an older gateway carries are
ignored.

## Login outcomes

The callback tells a visitor what actually happened instead of one generic
refusal, and logs every denial (never the token) to the service's stderr:

- A callback whose nonce is unknown, already used, or expired, or whose token
  does not verify (expired, replayed, minted for another nonce) is usually a
  reopened link or a slow redirect, so it heals itself. A visitor who already
  holds a valid session is sent straight on to their `next` (validated as one
  of this workspace's origins; anything else lands on the shell). Anyone else
  is sent through the broker exactly once more, on a nonce the gateway records
  as the retry, with the "Continue as" step already confirmed. If that retry
  fails too, the visitor sees **"Sign-in link expired"** (403: "It may
  already have been used. Open the workspace link again.") -- never a
  redirect loop. Nonces stay single-use throughout.
- A missing or malformed grants file is **"Sharing is misconfigured"** (503),
  telling the visitor the owner must fix the workspace's sharing settings.
  `/_auth/verify` answers the same way for a non-owner mid-session; the owner
  is never grant-checked, so they still get in.
- A verified account with no grant is **"Not shared with you"** (403:
  "You're signed in as name@example.com. Ask the person who shared this page
  to give you access, then reload it.", naming the signed-in account's
  email). So is one whose only grants are
  per-service grants on internal apps (see "Grants") or on apps not
  registered, since those admit it nowhere, and, on any later request, a
  session with no grant for the app it is opening. The page has a Reload
  button and a "Sign in with a different account" button, a form that POSTs
  to `/_auth/switch-account` on the auth origin; that expires both session
  cookies and sends the visitor through the broker without `confirmed=1` and
  with `prompt=select_account`, so the broker asks which account to continue
  as and offers a different one, even where it would otherwise sign the same
  account straight back in (its `share_confirmed` cookie, or the share's
  owner). A broker that predates the parameter ignores it.
  The route takes only a POST whose Origin is one of this workspace's, so no
  link from another site can sign a visitor out (a GET is a 405; a POST from
  anywhere else gets the page below and keeps the session). The page sets its
  own `strict-origin` referrer policy: under the `same-origin` one caddy sends,
  a browser posts the form from an app's origin with `Origin: null`.
- A request from another site that the Origin policy refuses (a cross-site
  form post, say) is **"This page can't be opened from another site"** (403:
  "This is for your security. Open the page directly instead."), with an
  "Open this page" button that loads the same address with a plain GET.
- An address that is not one of this workspace's origins (an old or mistyped
  link, an app whose registration was removed) is **"Nothing shared here"**
  (403: "Check the link with the person who sent it."), before any session
  check.

## When the stack cannot come up

Bringing the stack up needs the connector twice (the certificate, then the
relay assignment). A failed attempt is not retried on the next 10-second tick:
the runner waits 15s, 30s, 1m, 2m, 8m, then 15m between attempts (a longer
connector `Retry-After` wins), and a refusal the connector marks as permanent
(any 4xx other than 401, 408 and 429, e.g. an invalid CSR) halts retries until
`share.env` changes -- a re-share, by whoever wrote it, starts over.

The same schedule covers everything else that keeps a stack from running, so
that no failure of the workspace's own turns into a stream of connector
requests:

- **The workspace's own disk or ports.** A step the workspace itself refuses
  (the disk is full or read-only, a directory cannot be written, a port is
  still taken, caddy or frpc is missing) is a failed attempt like any other,
  never the end of the runner. Whatever the attempt had started is stopped.
- **A stack that does not stay up.** A stack that goes down again (caddy
  exits, the connector withdraws every relay's certificate) is one more failed
  attempt, and the schedule starts over only once a stack has stayed up for
  five minutes. A stack whose caddy exits seconds after every start is
  therefore rebuilt at 15s, 30s, 1m, ... and not on every tick.
- **A runner that dies.** Before an attempt asks the connector for anything,
  the runner records it in `data/.state/share_gateway/start_attempts.json`
  (which share, which attempt, when). A runner that supervisord restarts
  finds the record and waits out what is left of the schedule's delay for
  that attempt, so a runner that keeps dying asks the connector on the
  schedule and not once per restart. Only the schedule is taken up: a longer
  `Retry-After` the earlier runner was given, or its halt, is not carried
  over. An attempt the record cannot be written for is not made at all:
  with the state directory unwritable the connector is asked for nothing. The
  record is removed once a stack has stayed up and at unshare, and another
  share's record is ignored; while it stands, restarting the service does not
  bring the next attempt forward (remove the file, or re-share, to try at
  once).
- **A certificate the disk cannot keep.** Before a certificate is asked for,
  the runner writes a probe file beside where it will be stored, and asks only
  if that worked.
- **A relay token the connector no longer recognizes.** A workspace's
  `share.env` can outlive its share on the connector: the account was
  suspended, the share was retired or turned off while the workspace could not
  be told, or the workspace was restored from a snapshot. The connector then
  answers `GET /shares/assignment` with HTTP 401, the one refusal of that
  request the runner tells apart from every other failure. At a start, the
  cached assignment does not stand in for it and the attempt fails. On a
  running stack's re-poll, the stack is taken down and that is the first
  failed attempt: frpc logs in to its relay again every 10 seconds for as long
  as it runs, and stopping it is what ends that. Either way the attempt is
  retried on the schedule and never halted. At the cap that is one request
  every 15 minutes, so a 401 the connector gave in error heals within 15
  minutes with nobody touching the workspace: a later 200 brings the stack up
  as usual. A re-share writes a new relay token into `share.env` and is tried
  at once. A certificate request the connector answers with 401 is retried the
  same way. A timeout, a connection error, a 5xx, a 429 or an answer that is
  not an assignment is not this case: a start falls back to the cache, and a
  running stack stays up.

  The runner learns that a token died at its next assignment poll
  (`poll_seconds`, up to 10 minutes), not sooner: it does not read frpc's
  output for refused logins. For that window each relay's ping cache answers
  the refused logins itself and asks the connector about them once a minute.

While a stack runs, a step its disk refuses (a relay's frpc config to
re-render, the assignment cache, the status stamp, a renewed certificate, one
relay's frpc files) is logged and tried again on a later tick: a full disk
never takes a serving stack down. A Caddyfile the disk refuses is logged, and
caddy takes the new routes over its admin API all the same: the file is only
what caddy starts from, and every stack start writes it.

Each outcome is written to `data/.state/share_gateway/status.json`:

```json
{"state": "retrying", "workspace_domain": "...", "failed_attempt_count": 2,
 "last_error": "certificate provisioning failed: ...", "is_support_needed": false,
 "next_retry_at": "2026-09-13T12:01:00+00:00", "updated_at": "..."}
```

`state` is `up`, `retrying`, or `halted`. `is_support_needed` marks a failure
only Imbue can clear, which the desktop asks the owner to report: the connector
refusing a certificate because the share's certificates are bound to another
key (`csr_key_mismatch`), or, on an `up` status, a relay presenting a
certificate other than the one pinned for it (that relay's tunnel stays down
until it presents the pinned one). `last_error` says which. While the
stack is up the runner rewrites the file once a minute, so `updated_at` says
whether a runner is alive to write it: the Imbue Studio desktop client reads
this file to explain a share that is not live yet, and disbelieves an `up`
stamped more than five minutes ago (a container restarted with its services
down leaves the last `up` behind until the services come back). A stack that
goes down is reported as `retrying` with what took it down, as is a runner that
restarted into a wait an earlier one left. A relay token the connector no
longer recognizes is reported as `retrying` too, with `last_error` reading
`the connector no longer recognizes this share's relay token (HTTP 401 from
/shares/assignment)` and `is_support_needed` false: it clears within 15
minutes of the connector recognizing the token again, and at once when the
workspace is shared again. A status the disk refuses is logged,
and the document it would have replaced is removed where the disk still allows
that, so the file never goes on saying `up` for a stack that is not. It is
removed at unshare.

The runner also records the share's domain (`SHARE_WORKSPACE_DOMAIN`) in
`data/.state/share_domain` whenever it reads new materials, and never removes it:
the shell builds each app's share address from it (`share_url` in its inventory,
the `link` of `workspace-layout list`), and an address an agent wrote under it
should keep opening the app's window after an unshare. A re-share keeps the
domain.

## Grants

`data/.secrets/share_grants.toml`:

```toml
[workspace]
users = ["3f1c..."]
emails = ["friend@example.com"]
email_domains = ["partner.org"]

[services.web]
users = []
emails = ["reviewer@example.com"]
email_domains = []

[services.chat]
users = []
emails = ["pair@example.com"]
email_domains = []
```

Workspace-level grants admit every service; per-service grants admit exactly
that service's origin (the shell and siblings stay 403), and only for an app
the registry does not mark `internal`. An internal app (the shell itself, the
terminal's pty) is reached only through a workspace-level grant: a per-service
grant on it admits nobody, and a visitor whose only grants are on such apps is
refused at login. One origin no grant reaches at all: the machine origin, which
is the owner's alone (see "The machine origin"). The gateway reads this from
`data/.state/apps.toml` on every request, beside the label map. Within a
scope the visitor's `user_id` is matched against `users` first, then their verified
email against `emails` (case-insensitive), then its domain against
`email_domains`. A document written before `users` existed reads as having
none.

A `users` entry is an account's user id, the durable identity. An `emails`
entry is an invitation: once a visitor with that verified email is admitted
(at the login callback or on any later request), the gateway rewrites the
document to hold their user id instead -- the email leaves every scope's
`emails` and the user id joins that scope's `users` -- so a later email change
on their account never revokes what the owner granted. The Imbue Studio desktop's
grants editor writes `users` entries directly when it can resolve an address
to an account.

Every writer of the grants file holds an exclusive `flock` on the sibling
`data/.secrets/share_grants.toml.lock` around its read-modify-write and
replaces the file atomically (a same-directory temp file, then a rename): the
gateway's upgrade and the desktop's `mngr exec` writes alike. A whole-document
save the desktop built before an upgrade can still land afterwards and put the
email back without the user id; the visitor keeps access through the email,
and the next visit upgrades it again.

The `[services.<name>]` key is the app's registered name (the `name` in its
`app.toml`). The chat app is one of them: its pages are served at
their own registered origin (`chat-<rand>.<domain>`), framed by the shell, so a
workspace-level grant admits the chat origin directly and a `[services.chat]`
grant narrows a visitor to it. A visitor holding only a per-app grant reaches
that app's origin and nothing else -- not the shell, so not the tabs the shell
arranges; the origin's own pages (a chat at `/<agent-id>`, the Files app's
listing) are what they see, and a `[services.files]` grant admits only the
Files app. Whether an app declares `system` (part of the workspace itself,
which the Imbue Studio Share tab lists under its System group) makes no
difference here. Nothing here is configured per app: caddy re-renders its
routes from the registry, so the chat origin (like every app's) is claimed and
routed as soon as the app registers.

## Request identity (what a service sees)

Every request that reaches a backend carries one gateway-set header, and a
service can trust it because caddy strips any inbound copy before
`forward_auth` and re-injects only the verified value from `/_auth/verify`.
(The strip is a site-level `request_header` directive, which runs ahead of
every route: the one with `forward_auth`, the auth label's, and the error
route that hands the gateway a request caddy could not serve.)

```
X-Imbue-Identity: {"owner":true,"user_id":"…","email":"…"}
X-Imbue-Identity: {"owner":false,"user_id":"…","email":"…"}
```

- `owner` is always present.
- `user_id` and `email` are always present over a share (a session only
  exists for a signed-in account, and a visitor's email is always verified).
- `is_from_web_client` is present, and `true`, only on a request the hosted
  web client's page sent to a workspace route (see "The web client's page").
- Nothing else. Profile data (display name, profile picture) is not in the
  header: it lives in the connector, and a consumer that renders it looks it up
  by `user_id`.

This is the same header the local `mngr forward` path stamps, so a service
codes against it identically whether reached over the relay or locally. On
the local forward the single authenticated user is the owner: for a shared
workspace the desktop hands the forward the owner's record and the header
carries it; for an unshared workspace it carries `{"owner":true}` and nothing
else, so a service must cope with the owner's identity being unknown. A
request with no header at all came through no current proxy; a service treats
it as `{"owner":true}`, never as a visitor.

Services key behavior on `user_id`; `email` is for display beside whatever
profile they fetch, never a substitute identity.

## The web client's page

The hosted web client (`SHARE_CHROME_ORIGIN`) is a page of another origin than
the workspace's. It frames the workspace, and it also calls two things itself,
with the workspace's session cookie: the workspace routes an internal app
serves (`/api/workspace/...`, the shell's), and the gateway's own
`/_agent/...` routes. For a request that names the web client's origin and is
for one of those paths (on an internal app's label for the first, on the auth
label for the second), and for no other request:

- caddy answers the browser's permission check (`OPTIONS`) itself, with the web
  client's origin, credentials allowed, the methods `GET`, `POST`, `PUT`,
  `PATCH` and `DELETE`, and the `Content-Type` header. The check carries no
  session and never reaches the app, whose request guard would refuse it.
- caddy adds `Access-Control-Allow-Origin` (the web client's origin) and
  `Access-Control-Allow-Credentials: true` to every answer of an app or of the
  auth step, a refusal of the gateway's included, so the page can read a `401`
  for a lapsed session. The not-responding page caddy answers when it cannot
  reach an app carries neither, so the page reads it as a workspace that did
  not answer.
- `/_auth/verify` checks the session as it does for every request, and marks
  the identity it stamps on a workspace route's request with
  `"is_from_web_client": true`. The app's request guard admits a request of
  another origin on that mark alone, and only on the routes the app names
  (`app_schema.request_guard`).

The mark does not ask for the owner: a grantee of the whole workspace gets it
too, as that grantee already reaches the terminal. A program that is not a
browser can send any `Origin` and gains nothing by it, since it holds no
session and the mark is set only on a request whose session the gateway
accepted. A share with no web client (`SHARE_CHROME_ORIGIN` unset) renders
none of this. Neither does one whose `SHARE_CHROME_ORIGIN` is not a plain
http(s) origin (a scheme, a host and at most a port): the value is written into
caddy's matchers, so anything else is read as no web client, the share comes up
without one, and the gateway's log says so.

The frame's session cookie is kept in one partition for every account the
browser signs in to on the web client, so it says nothing about which account
the page now shows: after a switch it still holds the account before. The page
therefore names its account on every address it loads in a frame, as the query
parameter `imbue_expected_user_id`. A page load that names an account whose
session the browser does not hold (someone else's, or none) is sent through the
broker again, with the account passed on as `expected_user_id`; the broker
signs in whoever the connector's session is, which is the page's account, and
asks no "Continue as" when that is the account named. A page load whose session
is the named account's is sent on to the same address without the parameter.
The parameter never admits anything: the address the page lands on is verified
like any other, and a request that is not a page load ignores it. `/_health`
answers a browser holding a session whose it is (`user_id`), so the page signs
a workspace in again only where the session is another account's and the
gateway is one that reads the parameter.

`share_gateway/web_client.py` holds the paths, the mark's name, the account
parameter and what the permission check allows.
`system/test_web_client_routes.py` holds the paths and the mark's name to what
the shell serves and what its request guard reads; the account parameter's
other side is the web client's, in the mngr repo.

## The machine origin

The registry row named `machine` is no app. It is the address of the signed
listener of the doorway that serves this workspace: port 1990 on the machine
(`host.docker.internal`), or on this container's loopback for a workspace the
user's own computer serves. The workspace's boot writes the row when the
environment names `LATCHKEY_GATEWAY` and removes it when it names none
(`system/libs/bootstrap/README.md`), and no app can register under the name.
The gateway serves the row as an origin, `<machine label>.<workspace domain>`,
and the owner's hosted web client sends its signed requests there
(`POST /doorway/v1/signed` and `GET /doorway/v1/signed/key`): each one is
signed by the owner and encrypted to the doorway, and each answer is signed
and encrypted back, so nothing in the workspace can read one, change one or
make one. The gateway and caddy only carry them
(`specs/web-desktop-consolidation/phase_9_signed_path.md` in the mngr repo).

- **Who reaches it.** The owner's session, and nothing else. `/_auth/verify`
  refuses a visitor with 403 whatever their grant, a grant of the whole
  workspace included, and refuses a bearer admission token with 403 whatever
  the visiting agent's scope, before it looks at the grants file or at the
  agent's grant. A request with no session is answered as on any origin (401,
  or the broker for a page). A workspace-scope agent's `apps` list never names
  the origin, and a visitor's `/_health` names no origin at all.
- **How a client finds it.** `GET /_health`, on any origin of the workspace,
  with the owner's session: the `services` member maps each registered name to
  its label, and `services.machine` is the machine origin's. A workspace whose
  `services` holds no `machine` has no machine origin: its template is from
  before the row, or its environment names no latchkey gateway.
- **The path and the headers.** Caddy proxies a request to the listener under
  the path it arrived with. It sets and removes nothing the doorway reads: the
  request's `Content-Type`, `Content-Digest`, `Signature`, `Signature-Input`,
  `X-Exec-Audience` and `X-Exec-Public-Key` arrive as the page sent them, and
  the answer's `Content-Digest`, `Signature` and `Signature-Input` come back as
  the doorway sent them. The `Authorization` header and the session cookie are
  taken off, as for every origin.
- **The permission check.** For a request that names the web client's origin
  (`SHARE_CHROME_ORIGIN`), caddy answers the browser's `OPTIONS` for every path
  of the origin itself: the web client's origin, credentials allowed, the
  methods `GET` and `POST`, the headers `Content-Type`, `Content-Digest`,
  `Signature`, `Signature-Input`, `X-Exec-Audience` and `X-Exec-Public-Key`,
  and the same ten minutes a browser may keep the answer for. Every answer to
  such a request carries `Access-Control-Allow-Origin`,
  `Access-Control-Allow-Credentials: true` and
  `Access-Control-Expose-Headers: Content-Digest, Signature, Signature-Input`,
  without which a browser hides from the page the three headers it verifies
  an answer by. A permission check that reached `/_auth/verify` for this
  origin anyway is held to the owner's session, where an app's is let through
  for the app to answer.
- **No workspace routes.** The origin is internal in the registry, but the
  workspace routes' block ("The web client's page") does not cover it, and
  `/_auth/verify` never marks a request to it as the web client's.
- **No compression.** The doorway's bodies carry content types of their own
  (`application/vnd.imbue.doorway-key`, `-envelope` and `-refusal`), none of
  which caddy compresses, so the digest a body is signed with is over the
  bytes the browser receives.
- **When nothing answers.** While the listener is closed (the workspace has no
  web access on its machine) caddy cannot reach the port and answers the
  not-responding page, which carries none of the headers above, so the page
  reads it as a machine it did not reach.

`share_gateway/web_client.py` holds the row's name and what the permission
check allows and exposes.

## The access log

caddy writes one JSON line per request it serves, to
`data/.state/share_gateway/access.log`: when, the visitor's address (the real
one, from the PROXY protocol header the relay's frpc stamps), the origin the
request named (an app's label host), the method, the path, the protocol, the
status, the response size and the duration. It is the owner's own record of
every request the share served, for debugging an app and for seeing a flood
of probes or refusals.

It never carries a header, a query string or a response header: the session
cookie and a visiting agent's admission token ride request headers, the login
callback's handoff token rides the query string, `Set-Cookie` rides the
response headers, and an app's own headers may carry that app's credentials.
caddy's log filter deletes all three wholesale (`User-Agent` goes with them)
and cuts the query string from the URI. Nothing in a line says who the
requester was; identity lives in the request counts below.

The log rolls at 8 MiB, keeping 4 rolled, compressed files for at most 30
days, so it never takes more than about 40 MiB. Unsharing leaves it in place;
the next share appends to it. The gateway's own process logs no request
line of its own (caddy's supersedes it); it still logs every denial.

## The request counts

The gateway counts every request caddy asks it about (`/_auth/verify`) and
writes the counts once a minute to
`$MNGR_AGENT_STATE_DIR/events/gateway_requests/events.jsonl`, the services
agent's events directory, one record per minute and key under the standard
event envelope (`type` `gateway_request_count`, `source` `gateway_requests`):

```json
{"timestamp": "2026-11-04T17:23:00.000000000Z", "type": "gateway_request_count", "event_id": "evt-...",
 "source": "gateway_requests", "window_start": "2026-11-04T17:22:00+00:00", "window_seconds": 60,
 "service": "worldbuilder", "requester_kind": "user", "requester_id": "3f1c...", "method_class": "read",
 "outcome": "allowed", "request_count": 41}
```

- `service` is the registered app name the Host resolved to (never the
  label), empty for a host that is not one of the workspace's origins. The
  machine origin is counted as `machine`.
- `requester_kind` is `owner`, `user` (a visitor with a session, whose
  `user_id` is `requester_id`), `agent` (a visiting agent, its id in
  `requester_id`), `none` (no session or token), or `overflow`.
- `method_class` is `read` (GET, HEAD, OPTIONS), `write` (any other method)
  or `websocket` (an upgrade, whatever the method).
- `outcome` is `allowed` or `denied:<reason>`, the reason one of
  `foreign_host`, `origin`, `agent_access_unconfigured`, `agent_token`,
  `no_session`, `grants_misconfigured`, `no_grant` and
  `registry_unavailable`. A redirect to the broker counts as
  `denied:no_session`; a CORS preflight of the hosted chrome that reaches the
  auth step counts as allowed by nobody. A page load that names the session's
  own account (`imbue_expected_user_id`) counts as allowed under that session
  when it is sent on without the name, and the request it is sent on to is
  counted again on its own. At the machine origin a visitor's request counts
  as `denied:no_grant` and a bearer token's as `denied:agent_token`.
- `timestamp` is the window's end, when the count became final; a replay of
  the stream is deduplicated by `event_id` downstream.

Never a path, a query string, an address or a header. The auth label's
`/_auth/*` and `/_agent/*` surfaces, `/_health`, and the web client's
permission checks for an internal app's workspace routes
(`/api/workspace/...`) and for the machine origin, which caddy answers itself,
are routed without the auth step and are not counted (the access log has
them). A request answered with the "Starting up..." or not-responding page is
counted once, by the auth step it passed before caddy found no app to hand it
to.
A window keeps at most 256 distinct keys; every further key folds into one
`overflow` record, so a flood bounds itself. The stream archives itself at
32 MiB (`events.jsonl.<timestamp>.gz`, two kept), the `event_streams`
library's rule. A gateway that stops flushes every window, the open one
included; one that dies loses the windows not yet flushed, up to about two
minutes. With
`MNGR_AGENT_STATE_DIR` unset nothing is counted.

The analytics collection of an explorer-plan workspace reads this feed and
the shell's `window_opened` and `window_input` client-activity events
(`specs/minds-app-usage-signals/spec.md` in the mngr repo); the access log is
never collected. See `docs/system/analytics-collection.md`.

## Visiting agents

A coding agent running outside the workspace (on the user's laptop, in a cloud
agent product, on a collaborator's machine) can be invited in the way a person
is, and then works through the workspace with exactly the workspace's authority
(`specs/studio-agent-access/spec.md` in the mngr repo). Agents are a grant kind
of their own, kept apart from the human grants in
`data/.secrets/agent_access/grants.toml` (one `[[agents]]` table per grant,
written only by this service and its `agent-access` CLI, so a desktop that
rewrites `share_grants.toml` wholesale can never touch them) and admitted by
the same gateway:

- **The invite.** `POST /_agent/invites` (a session cookie of the owner or of a
  visitor with a workspace-level grant, or the bearer token of a workspace-scope
  agent) mints a one-time code: twelve Crockford base32 characters, twenty-four
  hours, consumed by one join, burned after five failed attempts. A request
  that relies on a session cookie, here and on the grant routes below, is held
  to the Origin policy `/_auth/verify` applies (a non-GET with a foreign
  `Origin` is answered 403), since caddy routes `/_agent/*` to the gateway
  without that step. It answers
  the code, the invite's id, and the instruction block the inviter copies
  (which names the day and the time the code expires), rendered from
  `.agents/shared/references/visiting-agents-invite.md`. The scope is chosen at
  minting: `workspace` (every origin, and the routes that run a command and
  read or write a file) or a list of grantable app names (those origins
  only). The desktop mints through
  `agent-access invite` over `mngr exec`, which also works while the workspace
  is unpublished.
- **Waiting invites.** The code is stored only as its hash, so each invite has
  an id of its own (`vi-` and 32 hex characters) that says nothing a join could
  be made with. `GET /_agent/invites` lists the invites not yet used, expired
  or cancelled (`{"invites": [{"invite_id", "scope", "granter", "name_hint",
  "created_at", "expires_at", "grant_expires_at"}, ...]}`, never a code): the
  owner sees every one, anyone else the ones they minted.
  `DELETE /_agent/invites/<invite_id>` cancels one (the owner any, an inviter
  their own), after which its code is refused like an unknown one; it answers
  `{"cancelled": "<invite_id>"}`, or 404 when no such invite waits.
- **The join.** `POST /_agent/join` on the auth origin, unauthenticated and rate
  limited per client address, takes `{code, public_key, name, proof}`: the
  agent's own Ed25519 key (generated by the helper and never leaving the
  agent's machine), the name it chose (held to the granter-written-name rule),
  and the proof that it holds the key's private half (below). It writes the
  grant and answers the admission token (shown once, stored hashed) and the
  app origins the scope admits. The grant is the whole of the agent's
  authority: nothing is written outside the agent-access files. A key that
  already holds a grant re-joins, and the invite is merged into that grant, so
  a join never takes access away: two lists of apps become their union, the
  whole workspace on either side is the whole workspace, and the grant expires
  at the later of the two expiries (never, when either has none). The grant
  keeps its agent id, the name it first joined with and its first granter; the
  token is replaced and the invite is consumed. The answer's `scope` is what
  the agent now holds, and `is_merged` says an earlier join's access is part of
  it.
- **The proof of the key.** A join is matched to a grant by the key it
  presents, and a merged join gains that grant's access, so every join, a first
  one included, must show that its sender holds the key's private half.
  `proof` is `{"signature": "<base64>", "created_at": <seconds since the
  epoch>}`: the Ed25519 signature, by the presented key, of these five lines
  joined by a line feed (`join_proof_message` in `agent_access`,
  `joinProofMessage` in the helper):

  ```
  imbue-workspace-agent-join-v1
  <the workspace's auth origin, https://<auth label>.<workspace domain>>
  <the hex SHA-256 of the code, exactly as the join sends it>
  <the OpenSSH SHA256 fingerprint of the presented key>
  <created_at>
  ```

  The invite code is the challenge: the workspace minted it, it joins once, and
  it is signed in, so there is no second request and nothing for the gateway
  to remember. The auth origin is the audience: a workspace that was handed
  another workspace's code could have an agent join it and pass the agent's
  signature on, and the signature would name the wrong address. The gateway
  checks the proof after it has found the invite and before it consumes it or
  reads a grant, with these refusals:

  - no `proof` at all (a helper from before joins were signed): 400, the code
    is left whole and the attempt is not counted, and the sentence says where
    the workspace's current helper is;
  - a proof that is not the presented key's signature of that message (another
    key, another workspace's address, another code, a proof of another shape):
    403 with the same advice, counted against the code like a wrong key;
  - a `created_at` more than five minutes before the invite was minted or more
    than five minutes after now: 403 with a sentence that says to check the
    clock, not counted, since the signature already showed whose key it is.
- **Admission.** `/_auth/verify` accepts `Authorization: Bearer <token>` beside
  the session cookie. The token names a grant; the grant's scope decides which
  origins it may reach (workspace scope reaches internal apps too, an app scope
  only its apps while they are registered and not internal, and no scope
  reaches the machine origin); the Origin policy
  is skipped, since a bearer header is never ambient; and the identity handed on
  is `{"owner":false,"agent_id":...,"agent_name":...,"granter":...}` with no
  `user_id`. Caddy strips the `Authorization` header before the backend sees
  it, as it strips the session cookie.
- **Commands and files.** Three routes on the auth origin act with the
  workspace's own authority. Each answers `Authorization: Bearer <token>`
  alone, never a session cookie, and only a token whose grant has workspace
  scope (an app-scoped grant is answered 403); the grant is looked up on every
  request, so revoking it ends access at the next one. No request is signed
  and no answer is: the token is a bearer credential with the grant's whole
  reach, which it already was, since it admits its holder to the terminal.
  A refusal is `{"error": "..."}`.
  - `POST /_agent/run` takes `{"command": ["<word>", ...], "cwd": "<dir>",
    "timeout_seconds": <number>}`. The command is run directly, not through a
    shell, with no input, as the user the gateway runs as, in `cwd` (the
    repository root when none is given; a relative one is under it). It may
    take `timeout_seconds`: 600 when none is given, never less than 1 or more
    than 3600. The answer is `application/x-ndjson`, one line per line of
    output as the command writes it, `{"type": "stdout" | "stderr", "data":
    "<the line>"}`, and a last line with the exit: `{"type": "exit", "code":
    <n>}` (`-1` for a command a signal ended), `{"type": "exit", "code": null,
    "timed_out": true}` for one that ran out of time, or `{"type": "exit",
    "code": null, "error": "..."}` for one that could not be started. A
    command that ran out of time has what it had written by then, a line it
    had not ended included, sent before that last line. The
    command is finished when it has exited and nothing it started still holds
    its output open.
  - `POST /_agent/files/read` takes `{"path": "<path>"}` and answers
    `{"exists": true, "content_b64": "<base64>"}`, or 404 with `{"exists":
    false}` for a file that is not there. A file over 48 MiB is refused, as is
    anything that is not a regular file.
  - `POST /_agent/files/write` takes `{"path": "<path>", "content_b64":
    "<base64>", "mode": "<octal digits>"}` and answers `{"written": true}`. The
    file is replaced through a temp file beside it and a rename, its directory
    is created, and its permission bits are `mode` (`600` when none is given).
    A request body may be up to 64 MiB.

  A path is taken as written when absolute and under the repository root
  otherwise; nothing confines it, since a caller that may run any command
  could reach any file that way. A command is killed with everything it
  started in its process group when its time runs out, when its caller's
  connection ends before the command does, and when the gateway stops. Nothing
  a command prints, no file's contents and no token is logged.
- **No agent's key is in `authorized_keys`.** At every start the gateway
  removes each line carrying the `imbue-agent-access agent_id=...` marker
  (`retired_agent_keys`), which a release that ran the owner-exec daemon wrote
  for an agent granted the whole workspace; every other line of the file is
  left alone. The read-and-replace holds `~/.ssh/authorized_keys.lock`, the
  lock every other writer of the file (the desktop's cross-workspace SSH
  grant) takes around its own read-and-write, so neither can overwrite the
  other's lines.
- **The empty `exec` member.** For a grant of the whole workspace, the join and
  `me` answers carry `"exec": {"origin": "", "audience": "", "host_public_key":
  ""}`; for a grant of named apps they carry no `exec`. Nothing reads the
  values. They are there for a copy of the helper from a release that ran the
  owner-exec daemon, which signs its `run`, `read` and `write` to the address
  `exec` names. With the empty values each of those fails on an address it
  cannot reach, so that copy re-reads `me`, finds that it is not the helper the
  workspace publishes, and prints its notice to reinstall, every time. With no
  `exec` at all it reads its grant as covering named apps only and says
  nothing. The helper this release publishes ignores the member, which goes
  when no such copy is left in use (`_RETIRED_EXEC_COORDINATES` in
  `agent_routes`).
- **The CLI's answers.** `agent-access <command> --json` prints one JSON
  document on stdout; a refusal or a misconfiguration is one JSON object on
  stderr, `{"error": ..., "kind": "refused" | "misconfigured"}`, with exit code
  2 or 3. `--granter`, `--revoker`, `--editor`, `--canceller`, and `--owner`
  are what the caller asserts:
  the CLI trusts whoever reached the workspace with exec, and each event it
  records says the CLI asserted it, as opposed to the gateway, which verifies
  its caller. `agent-access invites` and `agent-access cancel-invite
  <invite_id> --canceller <id> [--owner]` are the waiting invites' list and
  cancel, and `agent-access edit <agent_id> --editor <id> [--owner]
  [--add-apps <app,app>] [--remove-apps <app,app>]` the change to a grant's
  apps, each answering what its route answers.
- **What a client may ask for.** The grant list (`GET /_agent/grants` and
  `agent-access list --json`) carries `operations` beside `agents`: the name of
  everything this template's agent access can do beyond inviting, listing and
  revoking (`grants.apps.write`, `invites.read`, `invites.cancel`;
  `AGENT_ACCESS_OPERATIONS` in `agent_access`). A release adds names and never
  renames one, and a client offers a control only for an operation the list
  names; a list without the member is a template from before all of them.
- **Orientation.** `GET /_agent/primer` renders
  `.agents/shared/references/visiting-agents.md` with the skills index, the
  apps (each with the one-line purpose and the API-description address its
  manifest declares, `description` and `api_schema_path`), the connected accounts and granted permissions (read through latchkey,
  cached a minute), and the recent changes filled in, cut to the agent's scope;
  `GET /_agent/skills` is the index (name, description, path, a content hash
  per skill and when it last changed, computed once per HEAD commit); `GET
  /_agent/changes?since=` the git log since a time, the `update-self:` merges
  among it, and the skills touched. The skills and the changes are the whole
  workspace's, and an agent granted named apps can read neither: its primer
  has no Skills and no Recent changes section, and the two routes answer it
  403 with a sentence that says so. `GET /_agent/me` repeats the join answer
  minus the token and `is_merged`, so a helper can heal moved coordinates and
  learn of a change to its access.
- **The helper.** `helper/wsvisit.cjs` is a single Node 18+ script with no
  dependencies. The instruction block installs it from this repository on
  GitHub at the workspace's template commit (`agent_orientation.template_commit`:
  the commit the workspace was created from or last updated to, never its own
  HEAD, which bootstrap's initial commit puts past anything published; its tag when
  it has one)
  with its SHA-256 to check; `GET /_agent/helper` serves the same file (with
  `X-Helper-Version` and `X-Helper-SHA256` headers) as the fallback for an
  unpublished commit, and the join and `me` answers carry a `helper` object
  the script compares its own hash against, printing a notice to reinstall
  when they differ. It joins, runs commands and reads and writes files through
  the routes above with its admission token, reaches an app over the share
  with `get <app>/<path>` (the admission token as a bearer, sent to the
  workspace's origins only, waiting out an app that answers 503 with
  `Retry-After` while it starts), refreshes the skills index when its copy is
  a day old and prints what changed, and re-reads `me` and retries once when
  a request fails, except for a `run` that may already have started: that is
  reported rather than run again. A request the gateway calls wrong (a 400) is
  a usage error and is not retried. A command the access it holds on disk does
  not cover (an app the access does not name, a command for an access to named
  apps) is checked the same way before it is refused: it re-reads `me` once and
  answers from that, so an owner's change to an agent's apps takes effect with
  no new invite, and a request refused after that read is reported as outside
  the access rather than as a revoked one. With an access to named apps,
  `skills` and `changes` say they are not available and ask the workspace for
  neither. The key the helper generates at its first
  join is what names the agent to the workspace across joins, so a second join
  from the same machine adds to the access of the first, which the helper says
  as it joins; the helper signs each join with it (the proof above), for the
  auth origin it was told to join at, and nothing else. A copy from before
  joins were signed is refused at its next join and told where the current one
  is; the instruction block's first step installs the current one over it, and
  nothing else keeps a copy (the template repository serves a pinned commit,
  and `/_agent/helper` answers `no-store`). `WSVISIT_GATEWAY_ORIGIN`, set for
  a join, sends the helper's requests to that address while the join is still
  signed for the auth origin, which is how the end-to-end test reaches a
  gateway served on loopback. A copy that is not the one the workspace publishes says so,
  with where to reinstall it from, each time it joins or a request of its
  fails.
- **Grants, edits, revocation, audit.** `GET /_agent/grants` lists what the
  caller may see (the owner everything, anyone else what they granted);
  `DELETE /_agent/grants/<id>` revokes (the owner any, a granter their own).
  `PATCH /_agent/grants/<id>` takes `{"add_apps": [...], "remove_apps": [...]}`
  and changes the apps of a grant of named apps in place, under the same rule
  for who may (and adding an app, which gives access, also takes the reach
  minting an invite takes). The agent keeps its id and its token, and the
  change holds from its next request. Removing the last app removes the grant,
  which is recorded as a revoke. It answers `{"agent": <the grant>, "revoked":
  null}`, or `{"agent": null, "revoked": "<id>"}` when the grant went; 400 for
  an app that is not grantable or a body that names nothing to change, 404 for
  a grant the caller may not edit, and 409 for a grant of the whole workspace,
  which is only ever revoked. Nothing edits a grant into one of the whole
  workspace: that takes a join with a workspace invite.
  Invites and their cancellations, joins, app changes, revocations, and
  expiries land in
  `$MNGR_AGENT_STATE_DIR/events/agent_access/events.jsonl`, the owner's record
  of the grants' lifecycle. Nothing records what an agent ran: a workspace-scope
  agent holds the workspace's authority and can edit any file the workspace
  keeps, so such a log would prove nothing.

Grants, keys, and tokens survive an unpublish; only the tunnel goes away.
