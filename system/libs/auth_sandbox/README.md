# auth_sandbox

What runs inside a sign-in sandbox, and the script that builds its image.

A sandbox is a short-lived Modal sandbox built from this template's image.
It runs the Screen (the streamed Linux desktop) and latchkey's browser sign-in, so that a person using the Imbue Studio web client can sign a workspace in to a service that offers only a browser sign-in.
The web client frames the Screen, the owner completes the login there, and the tab carries the credential from the sandbox to the workspace's machine.
The sandbox then ends.

A sandbox that was created with a callback payload also signs in with the owner logging in in their own browser, the one the web client runs in.
The Screen then shows nothing: latchkey builds the authorization address here, the tab opens it for the owner, and the tab brings the callback back so that latchkey exchanges the code here ("A sign-in in the owner's own browser", below).

This library holds the sandbox's service (the routes the web client drives a sign-in through), the sign-in program the service starts, the claim watcher, the boot script and supervisord configuration, and the steps that build the image.
Nothing in a sandbox runs a command a caller names.

It is its own uv project, with its own `uv.lock` and venv, and not a member of the root workspace (the root `pyproject.toml` names it under `[tool.uv.workspace] exclude`).
Its `imbue-mngr-latchkey` dependency carries mngr plugins that a workspace's own mngr must not load, so only the sandbox image installs it, and no workspace syncs it.
Its mngr packages stay on the root's pin: `system/scripts/set_mngr_pin.py` moves both pins, and its `--check` refuses a tree where they differ (relock with `uv lock --project system/libs/auth_sandbox` after a move).

## Who talks to a sandbox

| Party | What it does | How |
|---|---|---|
| The connector | Creates the sandbox, waits until it is ready, claims it for one user, destroys it | The create environment, two health probes, the connect-info file and the claim file |
| The web client | Installs a session, starts and follows one sign-in, reads its result | The service's routes, with the control token |
| The owner | Logs in to the service in the streamed browser, or in their own | The Screen in a frame, with the Screen token; or a tab of their own browser, which the sandbox never sees |

The web client makes three secrets for one sign-in: the key `K` the credential travels under, the control token and the Screen token.
The connector is given the SHA-256 of each token and never a token or `K`.

## The sandbox's life

Every sandbox is made the same way, whether the connector keeps it warm in its pool or makes it when a sign-in asks for one.
It starts blank: nothing about a user is in it until the connector claims it.

1. The connector creates the sandbox with the environment below and `/opt/auth-sandbox/boot.sh` as its command, and writes the connect-info file once it has read the tunnels.
2. The boot script lays the sandbox out and starts the claim watcher, supervisord (the Screen and the service) and the Screen's stack.
3. For a sandbox it keeps in its pool, the connector waits until the sandbox is ready (below).
   Until a claim arrives the service has no control token digest and the Screen's gate has no owner token digest, so neither admits anyone from outside the sandbox.
4. The connector claims the sandbox by writing the claim file: a pooled one when a sign-in asks for it, and one it makes for a sign-in at once, without waiting for it to be ready.
   The watcher installs the two digests, and the web client can reach both services.
   For a sandbox made for its sign-in, the web client first waits until the service answers its health.
5. The web client sends the session, starts a sign-in, follows it, and reads the result.
6. At the claim's `expires_at` the watcher returns, and the boot script stops supervisord and exits, which ends the Modal sandbox.
   The sandbox also ends if supervisord dies or the watcher fails, and Modal's own timeout ends one nobody claims.

### What the connector passes at create

No secrets and nothing about a user, only these variables:

- `AUTH_SANDBOX_CHROME_ORIGIN` (required): the web client's origin, with no path and no trailing slash, such as `https://app.example.com`.
  The service answers a browser's permission check for this origin alone, and the boot script passes it to the Screen as `SCREEN_FRAME_ANCESTORS`.
  The boot script and the service both refuse to start when it is missing or is more than a bare origin.
- `AUTH_SANDBOX_REGION`: the region the sandbox runs in.
  The sign-in pins the Fortress launcher's country from it (`TILION_COUNTRY`), and its timezone too (`TILION_TZ`) when the session names none.
  `us-east` is New York, `eu-west` Dublin, `ap-northeast` Tokyo, and so on by longest prefix; an unknown region gets UTC and US.
  No geo lookup sits on the sign-in's critical path.
- `AUTH_SANDBOX_ID`: the sandbox's own id, which nothing here reads.
- `AUTH_SANDBOX_CALLBACK_PAYLOAD` (optional): what a sign-in in the owner's own browser hands latchkey to carry in the authorization request's `state`.
  It names the web client's callback address for the page the provider redirects to, and nothing about a user.
  A sandbox created with it offers such sign-ins, and one created without it offers the sandbox's browser alone.
  The service takes it as it is and checks only that it is at most 1024 characters of the base64url alphabet and `~`; with any other value the service refuses to start, as it does without an origin.

The sign-in reads one more, which the connector does not pass and the tests set: `AUTH_SANDBOX_LATCHKEY_BINARY` names the `latchkey` it runs, the npm global on `PATH` otherwise.

### Readiness

A sandbox is ready when both of these succeed from inside it:

```
curl -fsS http://127.0.0.1:8090/health
curl -fsS http://127.0.0.1:8793/health
```

The first is the Screen's health route and the second the service's.
The connector's own check for a pooled sandbox also needs the connect-info file it wrote (`/run/auth-sandbox-connect-info.json`) to be in place.
The service's health answers 200 only once the Screen's answers too, so from outside the sandbox the second address is the one readiness signal: the Screen's own health route is behind its gate.

### The claim file

The connector writes `/run/auth-sandbox-claim.json` when it claims the sandbox for a user.
It writes it atomically (a temporary file and a rename, mode 0600).
The file is outside `/run/auth-sandbox/` because a sandbox made on demand is claimed at once, possibly before the boot script has created that directory.

```json
{"control_token_sha256": "<64 lower-case hex digits>", "screen_token_sha256": "<64 lower-case hex digits>", "expires_at": 1764440400}
```

`auth-sandbox-await-claim`, which the boot script starts before supervisord, polls for the file every 250 ms and checks it: each digest 64 lower-case hex digits, `expires_at` a positive number of unix seconds.
A field it does not know is ignored.
It writes each digest to a file of its own under `/run/auth-sandbox/` (mode 0600, through a rename, so a reader never sees half a file): `screen_token_sha256` first, then `control_token_sha256`.
A connector that finds the control digest installed therefore finds both.
It then waits until `expires_at` and returns.

A claim that does not validate is logged and ignored, and the sandbox stays unusable until the connector destroys it; the watcher reads the file again only if it is replaced.
A claim whose `expires_at` has already passed admits no one: the watcher returns at once and the sandbox ends.

## The service

A small synchronous HTTP server (`auth_sandbox.service`, run as `auth-sandbox-service`) on port 8793.
In a sandbox it listens on every interface, and Modal serves it at an address of its own behind Modal's TLS.

### Who may call it

Every route but `GET /health` needs `Authorization: Bearer <the control token>`.
The service takes the SHA-256 of the token and compares it, in constant time, with the digest in `/run/auth-sandbox/control_token_sha256`, which it reads for each request.
With no digest file (a sandbox nobody has claimed), or one that is not a digest, it answers 401.
A request from loopback needs the token like any other: the sign-in browser shows pages that can reach loopback.

A browser's permission check (`OPTIONS`, which carries no token) is answered 204.
Only for the origin `AUTH_SANDBOX_CHROME_ORIGIN` names does the answer carry `Access-Control-Allow-Origin` (that origin), `Access-Control-Allow-Methods: GET, POST, PUT`, `Access-Control-Allow-Headers: Authorization, Content-Type` and `Access-Control-Max-Age: 600`.
Every other answer carries `Access-Control-Allow-Origin` for that origin alone, too.
The service never sets a cookie and never allows credentials.

### Routes

| Route | Body | Answer |
|---|---|---|
| `GET /health` | | 200 and `{"sign_in_methods": {"<service>": ["<method>", ...]}}` once the Screen's health answers 200 over loopback, 503 and `{}` until then; no token |
| `PUT /session` | The session, below | 200 and `{"sign_in_browsers": ["SANDBOX"]}` or `{"sign_in_browsers": ["SANDBOX", "OWN"]}` |
| `POST /sign-in` | `{"service", "account": "<name>" or null, "is_new_account": true or false, "registration": <object> or null, "method": "<method>" or null, "browser": "SANDBOX" or "OWN"}` | 202 and `{}` |
| `GET /sign-in` | | 200 and `{"state", "account": "<name>" or null, "detail": "<reason>" or null, "browser": "SANDBOX" or "OWN", "authorization_url": "<address>" or null}` |
| `POST /sign-in/callback` | `{"parameters": "<a query string>"}` | 200 and `{}` |
| `POST /sign-in/cancel` | `{}` or nothing | 200 and `{}` |
| `GET /result` | | 200 and `{"account", "bundle": {"store": "<base64>", "data_format_version": "<base64>"}}` |
| `GET /browser-state` | | 200 and `{"browser_state": "<base64>" or null}` |

A body is a JSON object, and a field the service does not know is ignored.
The session's body may be 6 MiB; every other body may be 64 KiB.

### The session

What a sandbox needs before any service is named:

```json
{"latchkey_key": "<K>", "browser_state": "<base64>", "fingerprint_seed": "host-3f9c...", "timezone": "America/Los_Angeles"}
```

- `latchkey_key` is `K`: 32 random bytes as base64.
  It is the sandbox store's `LATCHKEY_ENCRYPTION_KEY` and also the key the credential travels to the machine under, so nothing in the sandbox encrypts anything again.
- `browser_state` is the machine's `browser_state.json.enc`, already encrypted under `K`, as base64, or null.
  With it a second service is a consent click, not a login.
- `fingerprint_seed` seeds the launcher's fingerprint (`TILION_SEED`, a digest of it), so a service sees one device across the sign-ins that send the same seed; null seeds from nothing. At most 256 characters.
- `timezone` is the IANA zone the launcher reports (`TILION_TZ`); null takes the region's.

The last three may be null or absent.
The service writes the browser state into the sandbox's latchkey directory, then the two settings to `session_settings.json`, then `K` to `latchkey_key` (each mode 0600, through a rename).
A key on disk therefore means the whole session is in place.

Sending the session again replaces it: a session with no browser state removes the one before it, and a session under another key removes the store an earlier sign-in left under the old one.
While a sign-in runs the session is refused with `SIGN_IN_RUNNING`, and once one has succeeded with `SIGNED_IN`.
After a sign-in that failed or was cancelled it is taken, so a retry may send it again.

The answer lists the browsers the sandbox signs in through (`sign_in_browsers`): `SANDBOX` always, and `OWN` when the sandbox was created with a callback payload.
A sandbox from before it offered a second browser answers `{}`, which a web client reads as `SANDBOX` alone.

### A sign-in

`POST /sign-in` starts the sign-in program, `auth-sandbox-sign-in`, as a process of its own in a process group of its own, and answers at once.

- `service` is the service's name as latchkey spells one (`[a-z0-9][a-z0-9_-]*`).
- `registration` is what the machine's catalog answers for a service the machine registered itself: `{"origin", "login": {"url", "flow", "flow_params"} or null, "credential_header"}`.
  The program writes it into the sandbox's latchkey `config.json` as a registered service before it asks latchkey anything, with the function the desktop uses (`imbue.mngr_latchkey.catalog_registrations`), which holds a registration to its own origin; an MCP server's sign-in is also held to what its server publishes.
  A registration that is refused fails the sign-in, with the reason as its `detail`.
- `is_new_account` removes the browser state the session installed before the browser starts, so the sign-in does not land on an account that is logged in already.
- `account` is named to latchkey only for a service whose description says it cannot tell who logged in (`capabilities.detectsLoginAccount` false).
  Latchkey stores a detecting service's credential under the account it detects, and refuses a named account its store does not hold.
- `method` names a way to sign in to the service that it has beside its own sign-in, and is null, or left out, for its own.
  The methods are `imbue.mngr_latchkey`'s (`SIGN_IN_METHODS_BY_SERVICE`): `github` has `APP`, which authorizes the GitHub app the desktop authorizes, in the same browser on the Screen, in place of the personal access token latchkey otherwise creates.
  A method the service does not have is refused.
  A sign-in request ignores a field it does not know, so a sandbox from before `method` would take such a request and run the service's own sign-in.
  `GET /health` therefore lists the methods a sandbox runs, by service (`sign_in_methods`), and the web client names a method only to a sandbox that lists it for the service.
- `browser` is where the owner logs in: `SANDBOX`, the browser the Screen streams, or `OWN`, the owner's own browser.
  Left out, or null, it is `SANDBOX`.
  `OWN` is refused with `BAD_REQUEST`, naming the member, by a sandbox that does not offer it, and together with a `method`: latchkey's sign-in for the owner's own browser takes a service and no method.

`GET /sign-in` answers how the sign-in stands:

| `state` | Meaning |
|---|---|
| `IDLE` | No sign-in has been started |
| `RUNNING` | The browser is open and the owner is signing in |
| `SUCCEEDED` | The sandbox's store holds exactly one account of the service, which `account` names |
| `FAILED` | The sign-in ended without that; `detail` is latchkey's reason where it gave one |
| `CANCELLED` | The sign-in was ended by `POST /sign-in/cancel` |

`account` is the account's name as latchkey lists it, and the default account of a service that names none is the empty string.
`browser` is the browser of the sign-in that was last started, and `SANDBOX` before any was.
`authorization_url` is null for a sign-in in the sandbox's browser, and for one in the owner's own until latchkey has opened the address.

These fail a sign-in: latchkey storing no credential (a login the owner closed, a permission left unticked), a store that then holds no account of the service or more than one, a registration that is refused, a service that takes typed credentials (the web client sends those to the machine itself and never asks a sandbox), a program that could not be started or that ended without saying how.

A second `POST /sign-in` is taken after `FAILED` or `CANCELLED`, so the owner may try again in the same sandbox, and refused while one runs (`SIGN_IN_RUNNING`) or after one succeeded (`SIGNED_IN`).
Without a session it is refused with `NO_SESSION`.

`POST /sign-in/cancel` ends a running sign-in: the program, its process group, and every process it started, the browser included (Playwright puts the browser in a process group of its own, so each descendant is signalled itself as well).
Each gets a SIGTERM and three seconds, and what is left is killed.
In any other state it changes nothing, so it may be sent twice, and a sign-in that succeeded a moment earlier stays succeeded.

### A sign-in in the owner's own browser

A sign-in started with `browser: "OWN"` opens no browser in the sandbox.
The sign-in program runs latchkey's login for the system's browser, with the sandbox's callback payload in its preparation.
Latchkey builds the authorization address, starts `xdg-open` with it, and waits for the callback on a loopback server of its own, whose port is the last dot-separated part of the address's `state`.

In the sandbox `xdg-open` is a stand-in, `/opt/auth-sandbox/shims/xdg-open`.
It writes its one argument to the file `AUTH_SANDBOX_AUTHORIZATION_URL_FILE` names, with mode 0600 and through a rename, and exits 0.
For such a sign-in the program puts that directory first on its own `PATH` and sets the variable to `/run/auth-sandbox/authorization_url`, so the latchkey it starts runs the script; for a sign-in in the sandbox's browser neither is set.
The service removes the file before it starts any sign-in, so a second attempt never answers the address of the first.

`GET /sign-in` answers the file's content as `authorization_url`.
The web client opens that address for the owner in a tab of their own browser.
The provider redirects that tab to a page Imbue hosts, which reads the payload out of `state` and forwards the callback to the web client, and the web client sends the callback's query to `POST /sign-in/callback`:

1. The service refuses the request with 409 `CALLBACK_NOT_EXPECTED` unless a sign-in in the owner's own browser is `RUNNING` and has an authorization address.
2. It reads the `state` of that address, and refuses with the same code when the `state` among `parameters` is another, or is missing.
3. It takes the port from the last dot-separated part of that `state`, which must be digits.
   When it ends in no port the service refuses the request with the same code, and logs an error.
4. It sends `GET http://localhost:<port>/oauth2callback?<parameters>`, and gives latchkey's server ten seconds to answer.
5. It answers 200 and `{}` once the server has answered, whatever it answered.
   A server that does not answer is 409 `CALLBACK_NOT_EXPECTED`: the login has ended.

The port comes from the address the sandbox recorded itself, and never from the request.
How the sign-in then ended is read from `GET /sign-in`, as for any sign-in: a code latchkey exchanged ends it `SUCCEEDED`, and a refusal of the provider's, or a failed exchange, ends it `FAILED` with latchkey's reason.
The route may be sent twice: the second finds no sign-in running.
Cancelling ends latchkey, and with it the loopback server.

The Screen's display stays in the sign-in's environment: latchkey refuses a browser sign-in where it finds no graphical environment, though this one opens no window.
Such a sign-in removes no browser state, and the keyboard is not moved into any page.

### The result

`GET /result` answers the one account and the two files of the sandbox's store that hold it, as the store holds them, under `K`: `credentials.json.enc` as `store` and `data-format-version` as `data_format_version`, each as base64.
With `K` beside them they are the `bundle` of the machine's `credentials/add`.

`GET /browser-state` answers the sandbox's `browser_state.json.enc` as base64, or null when the sign-in left none or was of a new account (whose browser knew only that account).

Both answer 409 `NOT_SIGNED_IN` before a sign-in has succeeded, and both may be read again.

### Refusals

A refusal is `{"code", "error", "detail"}`, where `detail` is a string or null.

| Status | `code` | When |
|---|---|---|
| 401 | `UNAUTHORIZED` | No control token, another token, or a sandbox nobody has claimed |
| 400 | `BAD_REQUEST` | A body that is not the JSON object the route takes, or is over its limit; `detail` names the field |
| 409 | `NO_SESSION` | A sign-in was started before a session was installed |
| 409 | `SIGN_IN_RUNNING` | A session or a sign-in was sent while a sign-in runs |
| 409 | `SIGNED_IN` | A session or a sign-in was sent after a sign-in succeeded |
| 409 | `NOT_SIGNED_IN` | The result or the browser state was asked for before a sign-in succeeded |
| 409 | `CALLBACK_NOT_EXPECTED` | A callback was sent while no sign-in in the owner's own browser waits for it: none is running, it has no authorization address yet, the callback carries another `state`, the address names no port, or latchkey's server did not answer |
| 404 | `NOT_FOUND` | A path the service does not serve (after the token) |
| 405 | `METHOD_NOT_ALLOWED` | A method a route does not take (after the token) |
| 500 | `INTERNAL_ERROR` | The service failed, such as a store that is missing after a sign-in succeeded |

### What is never logged

A body, a token, and `K`.
The service logs each request's method, path and status, and a failure's kind.
A callback is a body like any other, and the request that repeats it to latchkey's loopback server is logged nowhere.
The sign-in program logs latchkey's errors, which never carry the key: `K` reaches latchkey in its environment, never in an argument.

### What the service keeps in memory

How the sign-in stands is held in the service's memory.
If supervisord restarts the service, the session's files are still in place but the sign-in is `IDLE` again, and a result that was not read is gone.

## The sign-in program

`auth-sandbox-sign-in <service> [--account A] [--fresh] [--method M] [--own-browser] [--registration-file PATH] --outcome-file PATH [--runtime-dir DIR] [--shims-dir DIR] [--latchkey-binary PATH]` is what the service starts; nothing else needs to.

It reads `K` and the fingerprint settings the service wrote, and runs latchkey's browser sign-in on the Screen as the desktop's Approve does (`imbue.mngr_latchkey.core.Latchkey`): minds' part of the config merged in, keeping the template's browser entry, then `auth_browser` with Imbue's Google OAuth client, the MCP redirect pin and the `browser-prepare` fallback.
With `--method` it runs `auth_browser_by_method` in place of `auth_browser`, in the same browser: for `github`'s `APP` the GitHub app is handed to that one sign-in and never registered with `latchkey auth prepare`.
With `--own-browser` it runs `auth_browser_in_own_browser` in place of `auth_browser`, with the payload from its environment (`AUTH_SANDBOX_CALLBACK_PAYLOAD`), the stand-in's directory (`--shims-dir`, `/opt/auth-sandbox/shims` in the image) first on its `PATH`, and `AUTH_SANDBOX_AUTHORIZATION_URL_FILE` set.
It names an account to latchkey by the rule of every sign-in, and exits 3 where the sandbox was created with no payload, the image holds no stand-in, or `auth_browser_in_own_browser` refuses the service as one whose login cannot return through the page Imbue hosts.
It runs under `K` (`LATCHKEY_ENCRYPTION_KEY`) with `TILION_NO_ACTIVATE=1`, `DISPLAY=:99`, the Screen's `XDG_RUNTIME_DIR` and `PULSE_SERVER`, `LATCHKEY_DISABLE_COUNTING=1`, the launcher's three pins, and no `LATCHKEY_GATEWAY`.

Playwright opens the browser on a blank page, whose address bar takes the keyboard, and navigates it over the DevTools protocol, which leaves the keyboard there; the login page's own field shows its focus ring all the same, so the owner would see two things focused and their first keys would replace the address.
So beside the sign-in the program waits for the browser's window to appear on the display (`xdotool search` by its class, polled every 250 ms for up to a minute) and then sends one Shift+F6 (`xdotool key`, as the Screen's viewer sends keys), which moves Chromium's focus from the address bar into the page and so to that field; measured on the template's Fortress, the move holds across the navigation.
A display that cannot be asked, or a window that never comes, is logged and left: the owner can still tap the page.

Its last act is to write how the sign-in ended to the outcome file (`/run/auth-sandbox/sign_in_outcome.json`, through a rename): `{"is_signed_in", "account", "detail"}`.
The service decides from that file and not from what the program prints, so a program that ends without one has failed.
It exits 0 when the sign-in succeeded, 1 when it failed, and 3 when the sandbox itself could not run it (no key or settings, no `latchkey` binary, a config or a directory that cannot be read or written).
It never runs `latchkey --version`: the image build pins the version and checks it.

Three more console scripts are not for the service: `auth-sandbox-await-claim`, the claim watcher (it exits 0 at the claim's end and 3 when it cannot install the claim), and two that run at image build only: `auth-sandbox-render-config`, which writes the template `config.json`, and `auth-sandbox-install-plugins`, which fetches the latchkey plugins.

## The tmpfs layout

Everything user-specific lives under `/run/auth-sandbox/` (mode 0700), which dies with the sandbox and is never snapshotted:

| Path | Written by | Holds |
|---|---|---|
| `control_token_sha256` | the claim watcher | the control token's digest, read by the service per request |
| `screen_token_sha256` | the claim watcher | the Screen's owner token digest, read by its gate per request |
| `latchkey_key` | the service, from the session | `K`, the session's latchkey encryption key |
| `session_settings.json` | the service, from the session | `{"fingerprint_seed", "timezone"}` for the sign-in's fingerprint |
| `sign_in_registration.json` | the service, at a sign-in's start | the registration of the service being signed in to, when the request carried one |
| `sign_in_outcome.json` | the sign-in program | how the last sign-in ended |
| `authorization_url` | the stand-in for `xdg-open` | the address latchkey opened for a sign-in in the owner's own browser, read by the service per request; removed at every sign-in's start |
| `latchkey/` | the boot script, the service, then latchkey | the sandbox's `LATCHKEY_DIRECTORY`: `config.json`, `plugins` (a link to the image's `/opt/auth-sandbox/plugins`), and under `K` `browser_state.json.enc`, `credentials.json.enc` and `data-format-version` |

Two files are beside that directory, because the connector may write them before the boot script has made it: `/run/auth-sandbox-claim.json` and `/run/auth-sandbox-connect-info.json`.

## The boot script and how the sandbox is reached

The boot script (`sandbox/boot.sh`, installed at `/opt/auth-sandbox/boot.sh`) creates the tmpfs layout, copies the template `config.json` into the latchkey directory and links the image's plugins there, starts the claim watcher and the sandbox's supervisord, asks the Screen to start its stack (`POST http://127.0.0.1:8090/api/start`), and waits for whichever of the watcher and supervisord ends first; then it stops the other and exits.

The sandbox's supervisord (`sandbox/supervisord.conf`) runs two services and the Screen's stack, and nothing else: no share gateway, no chat, no agents, no env-converge.

- `screen`: `screen-service --no-register` from the workspace venv, on port 8090. A sandbox has no shell for the Screen to register with.
- `auth-sandbox-service`: this library's service, from `/opt/auth-sandbox/venv`, on `0.0.0.0:8793`.
- The `screen-stack` group and the watcher: the workspace's own drop-ins (`screen-xorg`, `screen-pulse`, `screen-session`, `screen-neko`, `screen-watch`), named one by one, which the Screen service starts through `supervisorctl`.

The boot script sets `HOME=/home/user` and exports for the Screen:

| Variable | Value | Why |
|---|---|---|
| `SCREEN_LISTEN_HOST` | `0.0.0.0` | Modal's tunnel reaches the Screen from outside the sandbox |
| `SCREEN_OWNER_TOKEN_SHA256_FILE` | `/run/auth-sandbox/screen_token_sha256` | Turns on the Screen's gate (`system/apps/screen/README.md`, "Gate mode") |
| `SCREEN_FRAME_ANCESTORS` | `AUTH_SANDBOX_CHROME_ORIGIN` | Only the web client may frame the Screen; the gate needs it to start |
| `SCREEN_CONNECT_INFO_PATH` | `/run/auth-sandbox-connect-info.json` | Where the Screen reads the tunnel to its media port |
| `SCREEN_VIDEO_CODEC` | `vp8` | Every browser decodes VP8 over WebRTC (Firefox decodes H.264 only with Cisco's OpenH264 plugin) |
| `SCREEN_VIDEO_QUALITY` | `high` | A sign-in is mostly text, which stays sharp while a page scrolls |
| `SCREEN_FIXED_SIZE` | `1288x806` | One display size, exactly latchkey's login window, whatever the viewer's frame |
| `SCREEN_VIDEO_PROFILE` | `control` | 30 frames a second from the first frame: the sandbox exists for one person actively signing in |
| `SCREEN_DESKTOP_PANEL` | `off` | A session with no panel: the owner signs in through one browser window |
| `SCREEN_ICE_LITE` | `on` | neko as an ICE lite agent, since the Modal TCP tunnel is the one way to reach it |

The display's size is latchkey's login window: Playwright's 1280x720 viewport in a 1288x805 window, plus one row for the even height VP8 needs.
A display a small viewer shrank would cut the window off, and a larger one would spend the viewer's screen on empty desktop, so the viewer scales the picture to its frame.

The window fills the display only from its top left corner, where Chromium does not put a new window (it places one 10 px in).
So the browser latchkey launches is `sandbox/sign-in-browser.sh` (installed at `/opt/auth-sandbox/sign-in-browser.sh`, and named by the template `config.json`), which runs the Fortress launcher with `--window-position=0,0`; latchkey passes Chromium no arguments of ours.

The window is all browser only without a compositing manager.
Under one, Chromium draws its restored window's shadow inside its own X window (16 px left and right, 10 px above, 32 px below), so the 1288x805 window would show a 1256x763 browser framed in black.
So before supervisord starts, the boot script writes the user's `xfwm4` channel file (`~/.config/xfce4/xfconf/xfce-perchannel-xml/xfwm4.xml`) with `/general/use_compositing` false.

The sandbox is reached over Modal's own tunnels, with no relay and no certificate of ours in it:

| What | Port | Modal | Reached as |
|---|---|---|---|
| The Screen | 8090 | `encrypted_ports` | `https://<host>.w.modal.host`, gated: loopback, or the owner session the Screen token opens once the sandbox is claimed |
| The service | 8793 | `encrypted_ports` | `https://<host>.w.modal.host`, every route but the health one behind the control token |
| neko's ICE TCP mux | 59000 | `unencrypted_ports` | raw TCP at `<host>.r<n>.modal.host:<port>`, the WebRTC media |

## The connect-info file

The connector writes `/run/auth-sandbox-connect-info.json` (outside `/run/auth-sandbox/`, which is root-only) right after it reads the sandbox's tunnels, which may be before or after the boot script runs, so the boot script never touches it.
It is a connect-info document naming the raw TCP tunnel to the media port:

```json
{"candidates": [{"host": "<raw tcp host>", "port": <raw tcp port>, "protocol": "tcp", "guest_port": 59000}], "ice_servers": [], "expires_at": null}
```

The Screen reads it on every `GET /api/connect-info` (`SCREEN_CONNECT_INFO_PATH`) and answers the tunnel's hostname as the IPv4 addresses it resolves to (Firefox ignores a candidate named by a hostname), so the viewer's WebRTC reaches neko through the tunnel.
An absent or unreadable file is simply no answer from that broker.

## The image

`auth_sandbox.modal_image_build` builds the product `system/Dockerfile` into a Modal image, creates a sandbox from it, runs the steps of `image_build.py`, snapshots the filesystem and prints the image id.
The steps are:

1. The first-boot seed and the Screen's env.d unit (the stack and Fortress), as the CI image does them.
2. A check that the image carries the latchkey version `system/scripts/setup_system.sh` pins.
3. This library installed from its own lock into `/opt/auth-sandbox/venv`, on the workspace venv's Python, and a check that its packages import and accept that latchkey.
4. The boot script, the sign-in browser script and the supervisord config installed at `/opt/auth-sandbox/`, the stand-in for `xdg-open` at `/opt/auth-sandbox/shims/xdg-open`, and a check that the service, the sign-in program and the claim watcher are in the library's environment.
5. The template `config.json` rendered with the sign-in browser script as its browser, and verified with `latchkey ensure-browser --source existing-config`.
6. The latchkey plugins fetched into `/opt/auth-sandbox/plugins/`, and a check that latchkey describes each service they add (`latchkey services info <service> --offline`) from a directory laid out as the boot script lays one out.

Nothing of a user is in the image, and nothing is linked onto `PATH`: the stand-in's directory is on the `PATH` of one program, for one kind of sign-in.

### Latchkey plugins

Spotify, Garmin Connect and Strava are not built into latchkey.
Each is a plugin: a package under `<LATCHKEY_DIRECTORY>/plugins/<name>/`, which latchkey loads as it starts.
Without it latchkey answers `Unknown service`, and with a plugin it cannot load latchkey refuses to start, which is why the build checks them.

The image carries the plugins that `imbue-mngr-latchkey` pins (`imbue.mngr_latchkey.service_plugins.KNOWN_SERVICE_PLUGINS`: a repository and a commit each), installed with that package's own installer.
They are the ones the desktop and a workspace's machine install, and this template holds no copy of the commits: moving the mngr pin moves them, and a new image is what delivers them.

`auth-sandbox-install-plugins /opt/auth-sandbox` fetches each plugin's repository at its commit from GitHub during the build, and fails the build if one cannot be fetched.
The boot script makes `/run/auth-sandbox/latchkey/plugins` a link to `/opt/auth-sandbox/plugins`, so every sandbox's latchkey reads the image's copy and no sign-in downloads anything.

A tier's image is baked and recorded by the mngr repository's `just sandbox-image-bake <tag>` and `just sandbox-image-bake-from-worktree [dir]`, which run this build in the tier's Modal workspace and write the image's id into the tier's database under the template ref it was built at.
A tier's connector makes each sandbox from the image recorded for the ref its client's release channel pins.

To run the build by itself, run it from the repo root with Modal credentials for the target workspace (an activated minds environment, or a `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` pair):

```
uv sync --locked --project system/libs/auth_sandbox
uv run --no-sync --project system/libs/auth_sandbox --with modal python -m auth_sandbox.modal_image_build [--environment-name NAME] [--app-name NAME] [--image-id-output PATH] [--snapshot-ttl-seconds SECONDS]
```

`modal` is not a dependency, so it comes in for the one run.
The last two lines it prints are:

```
Auth sandbox image: im-...
Modal keeps it for 31536000 seconds, in the workspace that built it.
```

`--image-id-output` also writes the bare id to a file.
An image can be used only in the Modal workspace that built it, in every environment of that workspace.
Modal removes it once its lifetime has passed: a year, or what `--snapshot-ttl-seconds` names, where Modal's own lifetime for a filesystem snapshot is thirty days.

The build fetches `imbue-mngr-latchkey` from the commit this library pins, with no credential, so it needs the template on a public pin of mngr (`python3 system/scripts/set_mngr_pin.py --check` prints `public`).
The plugins come from public repositories, with no credential either.
The steps are plain data over a small sandbox interface, and the tests run them over a fake.

## Tests

The suite runs from this directory in its own venv, as the template's CI runs it (the root suite does not collect it):

```
uv sync --locked
uv run --no-sync pytest
```

- The unit tests run over fakes (`mock_latchkey_test.py`).
- The service's tests run the sign-in as a real process, `mock_sign_in_program_test.py`: the sign-in program over the fake latchkey, with the same arguments, outcome file and exit codes as the real one.
- `cli_test.py` runs the real sign-in program against a stand-in `latchkey` executable, which for a sign-in in the owner's own browser starts `xdg-open` as latchkey does and so runs the real stand-in script (`sandbox/shims/xdg-open`).
- A stand-in for latchkey's loopback server (`testing.latchkey_loopback`) takes the callbacks the service hands over.
- `test_sandbox_with_latchkey.py`, at the library's root with the ratchets, runs the session, the queries and a whole sign-in (all but the browser) against the real `latchkey` on `PATH`, the version `setup_system.sh` pins. It skips when there is none.
