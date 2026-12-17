# screen

The Screen: the workspace's one streamed Linux desktop, shown as one window of the
desktop interface and driven by the human or by an agent, one at a time
(`docs/system/specs/screen/spec.md`). An X server with the dummy driver on display
`:99`, XFCE, PulseAudio with a null sink, and [neko](https://github.com/m1k1o/neko) v3
streaming it over WebRTC make up the stack; this package is the service that owns
them, the viewer page, the control lease, and the `screen` command agents drive it with.

It runs as the `screen` supervisord program (`system/supervisord.conf.d/screen.conf`)
from the workspace venv (`.venv/bin/screen-service`, its one install), serving on
`http://127.0.0.1:8090`, the app's registered URL. The four programs of the stack form
the `screen-stack` supervisord group (`screen-xorg`, `screen-pulse`, `screen-session`,
`screen-neko`, one drop-in each, all `autostart=false`); the service starts them on
demand and the `screen-watch` event listener ends them together. The manifest declares
no `[preview]` table: the Screen owns the one X display, audio sink and stream, so no
throwaway copy can run beside the live one, and a change to it is verified live.

## The service

Identity comes from `X-Imbue-Identity`, read as every app reads it (`imbue.app_sdk.identity`;
a present header that does not parse is refused with 400). A header-less request is the owner's,
but only once the request guard every app installs ahead of its routes (`imbue.app_sdk.request_guard`)
has admitted it: the browser on the Screen is on loopback too, so a header-less request counts
only from loopback under a loopback `Host` (a page reaching the service through a rebound name
names that host instead), and a request a browser marks as a page of another origin's
(`Sec-Fetch-Site`, other than a GET or HEAD navigation such as the shell's frame) is refused with
403 whatever it carries. Agents' clients send no fetch metadata and use a loopback host, so they
are unaffected. In gate mode (below) the owner gate stands in that guard's place, the header is
not read, and every admitted request is the owner. A visitor, an identity whose `owner` is false,
may use only the viewer's routes (the
page and its assets, `/health`, `/api/schema`, `/api/state`, `/api/start`, `/api/connect-info`,
`/api/ws`, `/api/session`, `/api/control/take` and `/return`, `/api/input-seen`, `/api/screen-size`,
`/api/clipboard/image`, `/api/drop` and `/browsers/<name>/pending-url/cancel` with a visitor's
session id, and `/neko/`), where the lease arbitrates: a paste and a drop need the session in
control, a cancel the session in control or the owner. Naming the owner's session on those (its
id is in the state document while the owner controls) answers a visitor 403, and so does every
other route (`/api/run`, the agent verbs, the screenshot, the window tools, a session-less
`/api/screen-size`, `/launch/browser`, `/api/open-url` and the rest of the `/browsers` API).

- `GET /`: the viewer page (the frontend's build, `src/screen/static/index.html`; a
  placeholder until it is built), with its bundle under `/assets/`. A page load starts
  the stack when it is not running.
- `GET /api/state`: `{"lifecycle", "install_reason", "install_failure", "stop_reason",
  "stop_cause", "title", "video_id", "control", "screen_size", "chromium"}`. `lifecycle` is
  `installing` while the env.d unit has not installed the stack (with `install_failure`,
  the unit's exit code and error output, once env-converge recorded it failing in this
  boot), `starting` while the group comes up, `running`, or `stopped` with the
  `stop_reason` and the `stop_cause`: `requested` (Quit, the service's own shutdown),
  `start_failed` (a member leaving before the stack ran included), `crashed` (a member
  of a running stack left on its own), or `out_of_memory` (a member the
  memory guard's shed ledger names by pid; the service waits up to 3 seconds for that
  record, which earlyoom writes only after it has seen the process gone). `title` follows
  the frontmost X window ("Browser"
  for a Chromium window, the window's title otherwise, "Screen" for an empty desktop);
  `video_id` is the profile every viewer selects (below); `chromium` is the browser's
  `{"state", "name", "pending_url"}` (see "The browser"). While the stack runs the service
  reads the frontmost window every second from the display itself, with python-xlib
  (`windows.py`: the root window's `_NET_ACTIVE_WINDOW`, then that window's `WM_CLASS` and
  its `_NET_WM_NAME`, or `WM_NAME` when it sets only that), so keeping the title current
  starts no process. The connection is kept between reads, dropped when the stack stops or
  a read fails, and opened again by the next read; a failed read leaves the title as it was.
- `GET /api/ws`: the service's own events to viewers: `state` (the document above, on
  connect and on every change), `profile` when the chosen video id changes, `stopped`
  with a reason, `handoff_request` when an agent hands the Screen to the human.
- `POST /api/screen-size`, body `{"width", "height", "session_id"?}`: the controller's
  stage size in CSS pixels. The service rounds each dimension down to a multiple of 16
  (a dimension at or past the cap is the cap itself, since 1080 is not one), clamps to
  640x480 through 1920x1080, and when that differs from the current mode adds the RANDR
  mode `<w>x<h>_60` with `xrandr --newmode <cvt modeline> --addmode <output>` unless
  the output already advertises it, then has neko select it (`POST /api/room/screen`),
  which restarts the capture and broadcasts `screen/updated`. A report whose
  `session_id` is not the controlling human's answers `{"applied": false, "reason":
  "not the controller"}`; a report with no session is the `screen size` command's and
  is applied. Added modes are recorded in `data/.state/screen/modes.json` for the
  stack's life and forgotten when it ends. After an applied change the service has the
  window manager maximize the browser's main windows (see "The browser"). While the size is
  fixed (`SCREEN_FIXED_SIZE`, below) every report answers `{"applied": false, "reason":
  "fixed size"}` and nothing is resized, and `screen size WxH` exits 1 naming the size that
  stands.
- `POST /api/input-seen`, body `{"session_id"}`: the viewer's input relay reporting
  activity (throttled to one per two seconds client-side), the profile chooser's clock.
- `POST /api/clipboard/image`, multipart `session_id` and `image` (an `image/...` part; the whole
  body is capped at 10 MiB, refused 413 as it is read, chunked or not): the controller's pasted
  image, placed on the X clipboard of `:99` with `xclip` (local to remote, spec section 13). A
  session that does not control the Screen is refused.
- `POST /api/drop`, multipart `session_id` and `files` (the whole body is capped at 64 MiB, refused
  413 as it is read, chunked or not): the
  controller's dropped files, written into the Screen's desktop folder (below) under their own
  names (a clash takes `-1`, `-2`, ...; a name with a path separator or a leading dot is refused);
  answers `{"directory", "saved"}`. A session that does not control the Screen is refused.
- `POST /api/start`: start the stack (the stopped overlay's Start button).
- `POST /api/session`: a neko session for the requester's identity (`X-Imbue-Identity`;
  a header-less request is the owner): the service logs the human in to neko with the
  user password and a display name from the identity (the email's local part, else
  Owner or Guest) and answers
  `{"session_id", "token", "name", "is_owner"}`; the viewer uses the token under `/neko/`.
- `POST /api/control/take` and `POST /api/control/return`, body `{"session_id"}`: the
  human verbs for that session.
- `POST /api/control/acquire` (body `{"reclaim"}`), `/release`, `/handoff` (body
  `{"reason"}`): the agent verbs, with `X-Mngr-Agent-Id` and `X-Mngr-Agent-Name` as the
  fleet API has them.
- `GET /api/screenshot?quality=N&format=png|jpeg`: the display, from neko's admin
  screenshot route (PNG by default).
- `GET /api/windows` and `POST /api/windows/<id>/activate`: the X window list and
  raise, through `wmctrl`.
- `POST /api/run`, body `{"command": [...]}`: start a command on the Screen with
  `DISPLAY=:99` and the session's D-Bus bus (`unix:path=/tmp/screen-runtime/bus`),
  detached, in the `AGENT_SUBPROCESS` band; answers `{"pid"}`.
- `GET /api/connect-info`: `{"ice_servers", "candidates", "expires_at"}`, where the Screen's
  media port is reachable from this client and the relay servers to use (see
  "Connectivity"); `?relay=1` is the only time ICE servers are asked for.
- `POST /launch/browser`, body `{"url"?}`: the `browser` launch path; it starts the stack
  when it is down, starts Chromium when it is not running, opens `url` as a new tab in
  front when given, raises Chromium's window, and answers `{"path": "/"}`, the Screen's
  one page. A refusal (a `url` that is not an absolute http(s) URL, Chromium not
  installed) carries its reason under `detail`.
- `POST /api/open-url`, body `{"client_id", "url"}`: the `open:url` message handler. A
  link to a local address (`localhost`, `127.0.0.1`, `[::1]`, `*.localhost`) clicked in
  the workspace opens as a tab in Chromium, raised, and the Screen's page is shown to the
  client that clicked (the shell's `show` op); while an agent drives the Screen the page
  is held instead (below).
- `/browsers`, `/browsers/<name>/...`: the migrated fleet API the `browser`
  command drives (see "The browser").
- `/neko/...`: the reverse proxy to neko's HTTP and WebSocket on `127.0.0.1:8091`, with
  a rate limit on `/neko/api/login`.
- `GET /_static/app_contract.js` and `/_static/context_menu.js`: the shell's modules,
  served from this origin as every app serves them.
- `GET /health`: `{"status", "lifecycle"}`.
- `GET /api/schema`: the OpenAPI document of this API, built from the routes and the route table
  (`api_models.py` names what every route takes and answers; the manifest's `api_schema_path`;
  the app SDK (`imbue.app_sdk`)), for an agent that reaches the Screen from inside the workspace or
  over a share. A refusal on any route is `{"detail": ...}`.

The service listens on `127.0.0.1`; `--host`, or `SCREEN_LISTEN_HOST` in its environment, binds
another address (an auth sandbox binds `0.0.0.0`), which it refuses to do outside gate mode.

### An auth sandbox's settings

An auth sandbox (`system/libs/auth_sandbox/README.md`) is a short-lived Modal sandbox that runs
the Screen so that a person can sign in to a service in a streamed browser, framed by the web
client. Its boot script turns on gate mode (below) and the six variables here, which are read
once at service start and change the picture, the desktop and the stream. A workspace sets none
of them, and with all of them unset the Screen is a workspace's. A value the service cannot use
stops it at start.

- `SCREEN_VIDEO_CODEC`: `h264` (the default) or `vp8`, the codec neko encodes the three
  profiles in (see "Profiles, visibility and audio").
- `SCREEN_VIDEO_QUALITY`: `standard` (the default) or `high`, in any case; `high` needs
  `SCREEN_VIDEO_CODEC=vp8`. High runs each VP8 profile at twice its bitrate (`control` at 8000
  kbps), with a 2000 ms rate-control buffer (1000 initial, 1500 optimal) and the quantizer held to
  2..48, so text stays sharp while a page scrolls and right after it changes (see "Profiles,
  visibility and audio").
- `SCREEN_FIXED_SIZE`: `WxH`, the display's one mode: any size within 640x480 and 1920x1080 whose
  width is a multiple of 8 (CVT's cell) and whose height is even (the encoders' I420), not only
  one a report could produce. `xorg.conf` lists it first, so the X server starts at it,
  `neko.yaml` names it as neko's screen, and `POST /api/screen-size` no longer resizes; the
  viewer scales the picture to its frame. The service sizes no browser window on such a Screen
  (see "The browser"). A sandbox sets `1288x806`, latchkey's login window.
- `SCREEN_VIDEO_PROFILE`: unset (the default) or a profile's id, `idle`, `watch` or `control`, in
  any case. Set, every viewer is held on that profile whatever the lease and the input clock, from
  before the first stack start on; unset, the service chooses it (see "Profiles, visibility and
  audio"). A sandbox pins `control`, since it exists for one person actively signing in.
- `SCREEN_DESKTOP_PANEL`: `on` (the default) or `off`. Off, the desktop session runs without
  `xfce4-panel` (and without Thunar's daemon): before each stack start the service writes the
  user's `~/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-session.xml` (`xfce_session_config.py`,
  keeping the channel's other properties) to name a failsafe session of its own, `ScreenNoPanel`,
  which runs `xfwm4`, `xfsettingsd` and `xfdesktop`, with `/general/SaveOnExit` false so no saved
  session replaces it. xfconfd reads that file over the system one when the session starts.
  On, nothing is written.
- `SCREEN_ICE_LITE`: `off` (the default) or `on`. On, `neko.yaml` sets `webrtc.icelite`, so neko
  answers the viewer's connectivity checks without gathering or checking candidates of its own:
  a sandbox is reached on one candidate, its TCP tunnel, which the viewer names.

A sandbox also names its connect-info file with `SCREEN_CONNECT_INFO_PATH` (see "Connectivity")
and loads the viewer with `strip=off` (below).

### Gate mode

An auth sandbox serves the Screen on every interface, reached over Modal's TLS with no proxy in
front of it, so nothing vouches for the requester. The request guard cannot decide there: it would
refuse every request a tunnel brings, since none carries an identity a proxy stamped, and would
admit any request that set the header itself. So the sandbox's boot script sets
`SCREEN_OWNER_TOKEN_SHA256_FILE` (the path of a file that will hold the lower-case hex SHA-256 of
the Screen token the web client made for this sign-in) and `SCREEN_FRAME_ANCESTORS` (the web
client's origin), and with the first set the service installs the owner gate (`owner_gate.py`) in
the guard's place, built on the same checks (`workspace_layout.identity`). With the first unset
the guard stands and the service behaves as above; with the first set the second is required.

The file is read on every request that is not loopback. A pooled sandbox starts its Screen
before anyone claims it, and the sandbox writes the digest only at the claim, so until then (no
file, or an empty one) the gate admits loopback alone: no token opens a session and no session
cookie is accepted. A file that does not hold 64 lower-case hex digits, or cannot be read, is
logged and treated the same way.

- A request from loopback (`127.0.0.1`, `::1`) whose `Host` names loopback (`127.0.0.1`,
  `localhost` or `[::1]`, any port) is the owner, as in a workspace: the boot script's `/health`
  and `/api/start`, the watcher, the commands. A page that reaches loopback through a name of its
  own (a rebound or wildcard DNS name, over plain http, where the browser sends no fetch metadata)
  names that host, so it needs the owner session like any other request.
- A GET carrying `?owner_token=<token>` whose SHA-256 matches (compared in constant time) sets
  the owner session and answers 302 to the same path and query without `owner_token`; a token
  that does not match answers 401 `{"detail": "the owner token is not this Screen's"}`. The token
  stays good for the sandbox's life, so a frame's reload may present it again. The access log
  shows every `owner_token` value as `REDACTED`.
- Every other request, HTTP and WebSocket alike (`/api/ws`, `/neko/...`, any path), needs the
  owner session, else 401 `{"detail": "an owner session is required"}`, with no redirect.
- A request that its browser marks as made by a page of another origin (`Sec-Fetch-Site` neither
  `same-origin` nor `none`) answers 403 `{"detail": "only a page of this origin may call it"}`,
  the guard's own refusal, unless it is a GET or HEAD navigation (the web client's frame of the
  Screen, and the tab it opens). Every `*.modal.host` page is same-site with the Screen, so the
  browser sends the session cookies with such a page's requests and WebSockets too, and a page
  the sandbox's sign-in browser shows can reach the Screen over loopback, so this holds for
  loopback as well.
- The session is two cookies with the same value, `screen_owner_session` (`Secure; HttpOnly;
  SameSite=Lax; Path=/`) and `screen_owner_session_partitioned` (`Secure; HttpOnly;
  SameSite=None; Partitioned; Path=/`), with no `Domain`, for the browser reasons the share
  gateway's `session_cookie.py` gives: the first is the one a tab of its own sends, the second
  the one a cross-site frame sends. The value is an HMAC-SHA256 under a secret generated at start
  and held in memory only, so a restart ends every session. Every value the request carries
  under either name is tried: `modal.host` is not on the Public Suffix List, so any Modal
  customer's page can set same-named cookies for the parent domain.
- `X-Imbue-Identity` is not read: no proxy stamps it, so it is the client's own to set.
- `POST /api/run` answers loopback alone: a request that carries the owner session is answered
  403 `{"detail": "a gated Screen answers this route from loopback alone"}`. The session belongs
  to someone outside the sandbox, and nothing in a sandbox runs a command a caller names.
- Every response carries `Content-Security-Policy: frame-ancestors <SCREEN_FRAME_ANCESTORS>`,
  replacing any `frame-ancestors` directive a response already had.

The web client frames the viewer at `/?owner_token=<token>&strip=off`; the redirect keeps
`strip=off`. With it (`frontend/src/viewer_options.ts`; any other value, or none, changes
nothing) the control row above the stage becomes a small banner over the top of it, since the
web client draws its own controls. That frame is also the viewer's sign-in mode (the spec's
section 4.2, and `specs/sign-in-layer-cleanup/spec.md` in the mngr repository): sound is on from
the start, so that a challenge a service speaks is heard without a press, and the banner shows
the mute control only once the browser refused to play with sound; the picture sits at the top
of the stage, the media is kept while the page is hidden and a fresh picture asked for when the page
is shown again, and the session takes control as soon as it exists (below). The screencast alert
with its "Retry now", a dropped picture's "Reconnecting to the screen", and a refused verb's, a
drop's or a Send's notice are the banner while they apply, and with none of them it is the mute
control alone, drawn fainter, or nothing. A press on the banner is its own and never
reaches the Screen; a key pressed with one of its buttons focused goes to the Screen as a key on
the stage does, since the stage hears keys first. With no Take control button, a press or a key
on the stage while another human session holds control takes control (every session is the
owner's here); the press itself is not sent, input flows once the lease is this session's.

## The browser

The browser is a launch path of the Screen, not an app (spec section 16): one Fortress
Chromium with one profile, started by the `browser` launch path, `screen run`, or an
agent's `browser new`, its windows ordinary X windows the window manager
places (the user opens as many as they like; nothing pins or closes them), and never
stopped when its windows close (the user quits it from inside, `POST
/browsers/<name>/stop` ends it, or Quit ends the stack). The fleet keeps the browser
app's shape: browsers by name (`browser-1`, minted as the first free `browser-<N>`), a
cap of one launched browser, the profile under `$MNGR_HOST_DIR/browser-profiles/`
(`browser-use-user-data-dir-<name>`, the prefix an upgraded workspace's logins are found
under), and the tab manifest at `data/.apps/browser/instances.json`, checkpointed every
ten seconds while the browser runs, on every stop, start and close, and before the
service stops the stack (`ScreenStack.on_stopping`, while Chromium can still be asked).
When the stack ends (Quit, memory pressure, a member dying) the X server takes Chromium
with it and the browser is `stopped` for that stack life; the next stack start relaunches
it on its saved tabs unless the user had stopped it on purpose (the manifest's `stopped`
flag), and a workspace whose manifest is lost registers the profiles on disk as stopped
browsers rather than launching a Chromium nobody asked for. Chromium's processes are
remapped into the shared-browser band by the band sweep (below).

The browser's main windows fill the Screen because the service has the window manager maximize
them (spec section 7.2): after every launch of a Chromium by the fleet (a first start, a start
after a stop or a crash, a stack's restore) and after every applied size change. Chromium is
passed `--start-maximized` as a first hint, which it does not reliably honour here. After a
launch `ScreenService.fit_launched_browser_to_screen` waits up to 20 seconds, looking every 0.2,
for the first main window to appear and for every one to read as maximized; after a size change
`fit_browser_to_screen` makes one pass. Nothing looks at the windows between those moments, so a
window restored or resized by hand stays so until the next launch or size change. A main window
is one with the pid of a Chromium the fleet launched and a Chromium class, whose
`WM_WINDOW_ROLE` is `browser` (pop-ups, app windows and DevTools windows carry `pop-up`, dialogs
another role or none), whose `_NET_WM_WINDOW_TYPE` is unset or normal, and which sets no
`WM_TRANSIENT_FOR`; every other window, a Chromium the fleet did not launch included, is left as
it is, and so is a main window already maximized or fullscreen. `windows.py` maximizes with
`wmctrl -b add,maximized_vert,maximized_horz` and reads the hints from the display with
python-xlib (the env.d unit installs no `xprop`). A window tool that fails is logged and nothing
else changes. On a Screen of fixed size (`SCREEN_FIXED_SIZE`, an auth sandbox's) the service
sizes no window at all.

Opening a browser from the Screen itself lands in the same Chromium. XFCE's "Web Browser"
launcher and `exo-open --launch WebBrowser` resolve through `~/.config/xfce4/helpers.rc` to a
helper, and GTK programs resolve an `http(s)` link through `~/.config/mimeapps.list` to an
application entry; the service renders both, with the helper and application `.desktop` files
under `~/.local/share/`, at each stack start (`xfce_helpers.py`, merging with what the files
already hold; `xfdesktop_config.py` renders the `xfce4-desktop` channel's icon style to none
beside them, below). They name `screen-browser-open`, the Screen package's one-line script
(`scripts/screen-browser-open`, `exec screen browser open "$@"`) that the env.d unit installs
at `/usr/local/bin/screen-browser-open` and registers as the `x-www-browser` alternative, so
`sensible-browser` lands there too. `screen browser open [URL]` posts to `/launch/browser`.

The fleet API (`/browsers`): `GET /browsers` lists the browser with its lifecycle
(`init`, `running`, `crashed`, `stopped`), the Screen's lease as the fleet CLI reads it
(`controller` is `human`, `agent` or `nobody`), and its tabs; `POST /browsers` (`name`
and `url` optional) answers the one browser like the launch path does, or creates a
named one (400 for a bad name or URL, 409 for a duplicate or a full fleet, 503 while
Chromium is installing); `DELETE /browsers/<name>` ends it and deletes its profile;
`POST .../stop` and `.../start` end and relaunch Chromium with the tabs kept;
`POST .../close-tab` closes the tab in front (the last tab is replaced with a blank one
so the window stays); `POST .../pending-url/cancel` drops a held page (`session_id` in the
body or the query: the session in control may, and so may the owner, with or without a
session, since agents and the shell call it over loopback with none); `GET .../attach`
issues an agent its attach URL; `POST .../acquire`, `.../release` and `.../handoff` are
the Screen's lease verbs under the fleet's paths, so the fleet CLI's exit codes hold.

Agents drive Chromium through the CDP proxy on `127.0.0.1:8083` (its own port: the
service's is published to the desktop and an unauthenticated CDP endpoint must not travel
with it; `app.toml` declares it and neko's 8091 under `[[ports]]`, which keeps `app-install`
from giving either to a user app), at `ws://127.0.0.1:8083/<name>/<token>` with the token `attach` minted for one
agent. Every frame is gated on the Screen's lease: the token's agent may drive while it
holds the lease (a frame touches the lease's idle clock and the profile's input clock),
a free Screen is taken on the first frame, and a human holding control refuses the frame
with a CDP error that names `browser ls`, never closing the socket (a
dropped socket poisons a playwright-cli session for good). `Browser.close`, the incognito
context verbs, `Emulation.setDeviceMetricsOverride` and the download redirects are
refused outright; closing the last page is refused; `Browser.setWindowBounds` is allowed,
since the window manager owns the windows now. Discovery (`/json/version`, `/json/list`,
with and without a trailing slash) is served with the proxy's URLs substituted and
`Connection: close`. After a forwarded command the view follows the tab the agent
addressed.

Each `playwright-cli attach` starts a daemon (`cliDaemon.js`) that holds its session's connection
through the proxy and outlives the command that started it; only `detach` ends it. The service's
reap loop (`cli_sessions.py`) ends a session nothing can use any more: one whose token a later
attach replaced (the proxy refuses it for good), one whose browser stopped or is gone, and one that
has sent no frame for 30 minutes while its agent does not hold the lease. It runs the same `detach`
with the daemon's own working directory and environment, so the CLI finds the daemon's session
entry and the daemon exits with Chromium left running; a daemon still there afterwards is sent
SIGTERM. A script gets a session that ends with its block from `browser_session.driven_browser`,
a `with` block that reserves the browser, attaches under a name only it uses, and detaches and
releases however its body ends; a script killed inside the block never runs that, and leaves its
session to the reap loop.

The held-URL rule: a page the human asked to open (`open:url`, or the launch path's
`url`) while an agent drives the Screen is held rather than opened over the agent's
work; the viewer's agent overlay names it with "Take control and open it" and "Cancel",
and it also opens once the agent releases or hands off. A page asked for while Chromium
is still launching (an agent's own `new --url` among them) is not held: it is queued and
opens in front once the launch finishes. Agents queued for the Screen are woken through the chat messenger as the
browser fleet's were.

## Upgrading a workspace that ran the browser app

A workspace built before the Screen takes it through `update-self` like any
release; the apply does what the browser app's removal needs. The workspace
venv it syncs for the merged tree carries `screen` in place of `browser` (the
browser app's `agentic-browser-fleet` console script goes with it; the Screen's
is `browser`), and a per-app `browser` uv tool an older workspace still holds is
dropped the way every per-app tool is (`tool_env.py drop-app-tools`).
It builds the viewer with the other frontend bundles. It removes the browser
app's registry row before the restart, since no program re-registers it. The
restart ends the old `xvfb` and `browser` programs with the old supervisord,
which frees display `:99` for the Screen's Xorg. The Chromium profile under
`$MNGR_HOST_DIR/browser-profiles/` and the tab manifest at
`data/.apps/browser/instances.json` keep their paths, so the browser comes back
with its logins and tabs the first time the Screen starts it, and env-converge
installs the stack on the first boot after the update, the service answering
`installing` meanwhile.

## Bands

The stack's four programs and the watcher sit at `SCREEN_STACK` (850): above every worker
and every fresh chat (a chat left for hours climbs past it),
since the desktop is something an agent or the user launched, and below the programs on it,
since ending the X server takes all of them along. Programs started from the Screen itself
(the XFCE menu, a terminal on it) inherit the
session's band, the stack's own, so the service runs a raise-only sweep every ten
seconds (`band_sweep.py`, spec section 9.4): every descendant of `screen-session` below
its two children (the D-Bus bus `dbus-run-session` starts and the XFCE session it
runs, which keep the stack's band) whose executable is not one of the session's own
(`startxfce4`, `xfce4-session`, `xfwm4`, `xfce4-panel`, `xfdesktop`, `xfsettingsd`,
`xfconfd`, the D-Bus daemon) is raised to
`AGENT_SUBPROCESS` (900), and Chromium's processes, under the session or under the
Chromium the fleet launched, are remapped into the shared-browser band (910 to 960,
renderers at the ceiling) as the browser app's `oom_retag` did; a launch or a new tab
kicks a short burst of sweeps, since Chromium's processes self-write their values over
the seconds after. The sweep only ever raises, so repeating it writes nothing more.

## Profiles, visibility and audio

Three pipelines in `neko.yaml` (spec section 8.1): `idle` 5 fps 800 kbps one thread,
`watch` 20 fps 2500 kbps four threads, `control` 30 fps 4000 kbps four threads, each with a
one-second keyframe interval and `show_pointer` off. In H.264, the default, they are x264
constrained baseline with `tune=zerolatency`, `idle` at the ultrafast preset and the others at
veryfast. Firefox decodes H.264 over WebRTC only with Cisco's OpenH264 plugin, which Mozilla's
own builds download on their own but other builds may lack; without it neko cannot start the
video track ("codec is not supported by remote") and no WebRTC picture arrives. With `SCREEN_VIDEO_CODEC=vp8`
they are libvpx realtime (`deadline=1`, `cpu-used=8`, no lag) in CBR at the same bitrates, with
WebRTC's rate-control buffer (1000 ms, 500 initial, 600 optimal), 95% undershoot and the
quantizer held to 4..48 so small text stays legible while the picture moves; with
`SCREEN_VIDEO_QUALITY=high` each at twice its bitrate, with a 2000 ms buffer (1000 initial, 1500
optimal) and the quantizer held to 2..48. Measured on a scrolling text page, high lifts the
picture from about 46 to 54 dB (luma PSNR against the display) while it moves and removes the
dip each keyframe left for two seconds after it stops, at about 6 Mbit/s while scrolling and no
more than standard once still; neko has no bandwidth estimator, so the viewer's link must carry
that. The keyframe interval stays one second at either quality: neko does not answer a viewer's
picture loss indication with a keyframe, so the interval bounds how long a connecting viewer
waits for its first picture. neko evaluates
each `gst_params` value as an expression and prints the result with Go's `%v`, so a number of a
million or more would reach the encoder in exponent form (`3e+06`); vp8enc's bitrate, in bits
per second, is written `round(2500 * 1000)`, which evaluates to an integer. The service chooses one for
everyone from the lease and the input clock: `control` while a human holds control and
input arrived in the last ten seconds, `idle` while nothing has arrived for a minute
and no agent holds the lease, `watch` otherwise (a stack start counts as input, so a
fresh Screen streams at `watch` for its first minute); with `SCREEN_VIDEO_PROFILE` set it
is that profile throughout. Input arrives through
`POST /api/input-seen` from the controller's viewer and through every agent command.
The choice is re-evaluated every second, on every input and on every lease change,
announced as `profile` on `/api/ws`, and every viewer selects it with `signal/video`,
so neko runs one encoder.

A viewer is visible when its document is not hidden, the shell said `shown` (or never
said `hidden`), and its stage intersects the viewport; it re-evaluates on
`visibilitychange`, the shell's messages, intersection changes, and every 1.5 seconds.
Hidden for five seconds it sends `signal/close` (the WebSocket, the session and the
lease stay); visible again it sends `signal/request`. A viewer opened with `strip=off` (the
web client's sign-in frame) keeps its media however long it is hidden: the sandbox lives
for minutes and serves one person, who comes back from a password manager to a picture
that never left. Shown again, it asks for a fresh peer at once when its picture is not
connected, with ten seconds to connect, and answers a drop the browser reports in the moments
after the same way rather than escalating to the screencast, since its phone suspended the
transport; a socket whose close the browser has already reported is reopened at once, in
place of the reopen delay that follows a close (one whose close has yet to be reported cannot
be told from a live one, and reopens after it). In every viewer a picture that was shown and
then dropped keeps its last frame in view, with "Reconnecting to the screen" on the strip,
until a peer connects again; the opaque "Connecting to the screen" overlay is drawn only
before a session's first frame. The frame is a copy on a canvas over the video (taken when
the page goes hidden and when a shown picture's peer is given up), since a video element whose
track ended goes black in some browsers and a fresh stream is black until its first keyframe;
the copy goes on the first frame the fresh stream renders, and is taken again only once the video has rendered a frame since (a video that stopped rendering paints black, which must not replace a good copy). Neko stops the video encoder when
the last session has closed its media. Input is sent only while this viewer is the
controller and visible; a controller that goes hidden keeps the lease.

Every session requests video with `audio.disabled: true`; the strip's mute control sends
`signal/audio` with `disabled: false` for this session alone and unmutes the video element.
A viewer opened with `strip=off` (the web client's sign-in frame) starts the other way
round: its first request carries `audio.disabled: false`, the video element is not muted,
and the banner hides the mute control; a browser that refuses to play with sound
(`play()` rejects) gets the video muted and the control shown, and the next press or key
on the stage turns the audio on again once. Measured in a local Docker workspace (neko v3.2.0): with one viewer
streaming and audio disabled, `pulseaudio` sits at 0% CPU and neko at the video
encoder's cost alone (3.6% at `idle`); enabling audio from the strip puts `pulseaudio`
at 1% and neko at 7%, and closing the viewer takes both back to 0%. So neko does stop
the audio pipeline while every session has audio disabled, and the spec's fallback (a
null device until a session enables audio) is not needed. The capture device is the
null sink's monitor in any case.

## Clipboard, files and the phone

`xclipboard.py` (the browser app's bridge, carried over) owns the service's side of the X
clipboard: `xclip` sets and reads the CLIPBOARD selection and an XFixes watcher on `:99` notices
every ownership change while the stack runs. neko owns the text side, also through `xclip`, and
two facts about that pair shape the directions (verified against neko 3.2.0 and xclip 0.13):
neko's clipboard write sets one target (`text/html` when any HTML is sent, else `UTF8_STRING`),
and an `xclip` owner answers a request for any target with its one payload, so neko's read-back
of its own write reports HTML equal to the text. neko announces every change, its own writes
included, as `clipboard/updated` to the host session alone and with text only. So:

- Remote to local: on `clipboard/updated` the controller's viewer reads text and HTML from
  neko's `GET /api/room/clipboard` (host only) and writes them with the Clipboard API, taking
  HTML equal to the text as no HTML. A read whose text is what this viewer last sent, with no
  other remote change since, is the echo of its own write and is not written back. When the
  watcher sees an image target the service broadcasts `clipboard` (`{"kind": "image"}`) on
  `/api/ws` and the controller's viewer fetches `GET /neko/api/room/clipboard/image.png` and
  writes it, with the same echo rule by content hash. A write that fails for want of focus
  runs on the next focus.
- Local to remote: on paste, while this viewer holds control, the paste event's plain text goes
  to neko's `POST /api/room/clipboard`, never its HTML (an HTML-only X clipboard gives a URL bar
  or a terminal nothing to paste), unless the Screen already holds that text (just sent, or just
  copied there), in which case nothing is sent and the Screen's clipboard keeps its rich flavors.
  An image goes to `POST /api/clipboard/image` as this session, which the service accepts from
  the session in control alone (a visitor in control included). A paste chord (Ctrl+V, Cmd+V) is
  left to the browser so its `paste` event carries the data; once the remote clipboard holds it
  the viewer taps V with Ctrl held on the remote. A paste that did not cross, and a paste while
  this viewer does not control, say so in the strip. The viewer never reads the local clipboard
  (a programmatic read makes Safari and Firefox show a "Paste" button and Chrome a permission
  prompt); on a phone the bar's text field, whose own paste works, is the way to paste (below).
- The viewer's calls to neko's routes (`/neko/api/room/clipboard`, the image, the screencast,
  the logout) carry the session token in the `token` query parameter, as its WebSocket does,
  never as an `Authorization: Bearer` header: the share gateway reads such a header as a
  visiting agent's admission token and refuses the request, and strips it from what it
  forwards, so a bearer never reaches neko over a share.
- `keyboard/map` goes once per neko connection and again when this session takes
  control (only the host may set it), with the layout `navigator.language` suggests,
  `us` by default.

A file dropped on the viewer by the controller goes to the service's `POST /api/drop`, which
writes it into the Screen's desktop folder, `data/Desktop` under the workspace, where the Files
app shows it. The service names that folder as the desktop directory, and `data/Downloads` as
the download directory, in the session's `~/.config/user-dirs.dirs` before each stack start
(`user_dirs.py`, keeping the file's other entries, with `xdg-user-dirs-update` turned off in
`user-dirs.conf` so the session never moves them back), so Chromium's downloads land under
`data/` too. They are two folders because Chromium resets a download directory that equals the
desktop directory to its own default. The service then shows the
folder in a Thunar window on the Screen (raising the Thunar window already showing it, else
`thunar <folder>`, started as `screen run` starts a command, so it is shed before the stack),
and the strip says where the files landed. The desktop's own icons are off: `xfdesktop`
wants a double click for one, which a phone cannot give, and anything an icon would do belongs
in the panel, so the service sets the `xfce4-desktop` channel's `desktop-icons/style` to none in
`~/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-desktop.xml` before each stack start
(`xfdesktop_config.py`, keeping the channel's other properties; xfconfd reads the file when the
session starts). neko's own `upload/drop` route is not used: verified in a local Docker
workspace (neko v3.2.0), the files reach neko but its drag emulation (a GTK popup it drags
from the top-left corner with its own pointer moves) never maps its window on this stack and
the route answers 500 after neko's one-second wait, so a dropped file lands in the folder
rather than at the pointer.

Under the phone layout (a phone-sized viewport with a finger as the primary pointer, the shared
`PHONE_MEDIA_QUERY` and `TOUCH_MEDIA_QUERY` both; the shell gives pages no phone signal, and a
desktop window that is merely small is not a phone: it reports its size and the Screen resizes to
fit it) the Screen keeps its size and the viewer offers: a one-finger drag is a touch held and
moved on the Screen, so a page scrolls under the finger as on any phone (once the video is
pinch-zoomed the drag pans the view instead; a pinch zooms the drawn video, the viewer's own
transform, never a resize), a tap is a left click and a long press a right click at the mapped
point, a two-finger drag scrolls in wheel steps, a key row offers, first, Clear field (Ctrl+A and then
Backspace, to empty the field focused on the Screen) and Backspace (repeating while held), then
Ctrl, Alt and Shift (each latching for the next key), Esc, Tab, Scroll Up and Scroll Down (three
wheel steps each, for programs that ignore touch), and a Keyboard button focuses a hidden input
whose `input` and `keydown` events become neko key events, each as it arrives. Above those keys
the bar holds a text field the person can see, with Send. The field is the phone's own: its paste,
its password picker and its edit menu work in it as in any field (the hidden input offers none of
them), and nothing leaves it until it is submitted, so what autocorrect did to a word is seen and
put right before any key is sent. Send, or the keyboard's Enter, types the field's text on the
Screen as one key press per character and clears it, and the strip says so for a moment;
submitted empty, it sends Enter. A latched modifier is held for the first of those keys, as for
any next key. A Send made while keys cannot reach the Screen yet (the socket closed since the
phone put the page away; in a sign-in frame, the lease with another of the owner's sessions)
reopens the socket, takes the lease where it may, and waits for both with the button busy, five
seconds at most, then types, or keeps its text and says the screen is still reconnecting; one made
while another session holds control that this viewer does not take says so at once and keeps its
text. There is no Paste button: a programmatic clipboard read needs the browser's own confirmation at every
tap, and the field's paste does not. Taps and drags reach the Screen as touches: neko's xf86 input driver
(`neko_drv.so`, the `screen_touchscreen` device `xorg.conf` declares, its socket
`/tmp/screen-runtime/xf86-input-neko.sock`) is a direct-touch device whose pointer
emulation also moves the core pointer, and the viewer sends `control/touchbegin`,
`control/touchupdate` and `control/touchend` at the mapped points with the finger's pressure
when neko's `system/init` says `touch_events` (without the driver a drag pans the view as a tap
is a click); a long press stays a right click (X touch has no second button). The stack waits
for the driver's socket before starting neko, which dials it once and exits without it.

## The pointer

No cursor is in the video (`show_pointer` is off in every pipeline). neko v3.2.0 sends the X cursor
over the WebRTC data channel it opens on each peer, not over the WebSocket: on the channel's open and
on every cursor change, an `OP_CURSOR_IMAGE` (0x02) message with the width, height, hotspot and PNG
(`server/internal/webrtc/payload/send.go`, `server/internal/webrtc/manager.go`), and to peers that are
not the host an `OP_CURSOR_POSITION` (0x01) with the pointer's x and y. The viewer reads the channel
(`frontend/src/remote_cursor.ts`) and, while this session controls (or may take control, with nobody
holding it), gives the stage's CSS `cursor` the image with its hotspot as a data URI, shrunk with the
drawn video when the stage shows the desktop smaller than 1:1 and capped at 128 px a side (past which
Chrome and Firefox ignore a cursor image), with the browser's own pointer as the fallback when the image
cannot be drawn. A viewer that is watching keeps the default pointer; the position and neko's inactive
cursors (`session/cursors`) are not drawn. No picture has a pointer painted into it: neko's global
`capture.video.show_pointer` (on by default, and the flag the JPEG screencast pipeline takes, where the
per-pipeline flag covers the WebRTC pipelines alone) is set off in `neko.yaml` too, so in the screencast
the browser's own pointer is the one pointer.

The viewer carries the pointer-lock plumbing of spec section 12 (`frontend/src/pointer_lock.ts`:
a strip control that locks the pointer on the stage, the relative motion it yields while locked,
Escape releasing it in the browser itself), but the control is hidden: neko v3 has no
relative-motion event. Its `control/move` carries an absolute `{x, y}` only
(`server/pkg/types/message/messages.go` defines no delta message for pointer motion and
`server/internal/websocket/handler/control.go` no handler for one; the only deltas are the
scroll's), and integrating deltas into absolute moves breaks as soon as a relative-motion program
warps the pointer itself, which is what such programs do. `IS_RELATIVE_MOTION_SUPPORTED` turns
the control on once neko gains such an event.

## Connectivity

The stream is ICE over neko's UDP and TCP muxes on port 59000 inside the container (spec
section 5). Every create template publishes that port (`publish__extend = ["59000/udp",
"59000/tcp"]`; the `modal` template publishes only `59000/tcp`, since Modal tunnels carry TCP
alone), so the host reaches it at a host port the provider picked; a shared
workspace's visitors reach it through the relay's `screen-media` tcp proxy or through TURN.
Neko itself is told nothing about any of this: its candidates carry the container's own
address, and the viewer rewrites them.

`GET /api/connect-info` asks its brokers in parallel, each bounded (two seconds for candidates,
eight for relay servers: they are asked for only once the direct path has failed, and a broker
that holds no credential mints one through the connector and Cloudflare before it answers, which
has taken longer than two seconds), and answers the union:

- The desktop, through the latchkey gateway's `minds-api-proxy`
  (`$LATCHKEY_GATEWAY/minds-api-proxy/api/v1/agents/$MNGR_AGENT_ID/media-endpoints`, and
  `.../ice-servers` only with `?relay=1`), with the gateway password and permissions
  override mngr injects into the service's environment. Without a gateway or an agent id
  in the environment the desktop is not asked.
- The share gateway's loopback `GET http://127.0.0.1:8791/connect-info`
  (`system/services/share_gateway/README.md`), which answers only while the workspace is
  shared: the box's own published endpoints and one tcp candidate per relay at the share's
  media port. Its relay credential is asked for as `GET .../connect-info?relay=1`, and only
  with `?relay=1` here: the gateway mints the credential for such a request when it holds
  none, so the candidates request never costs a mint, and a mint (two seconds to connect,
  five for the connector's answer) fits inside the eight this service waits.
- When `SCREEN_CONNECT_INFO_PATH` names a file (an auth sandbox's
  `/run/auth-sandbox-connect-info.json`, which the connector writes with the sandbox's raw TCP
  tunnel to port 59000), that file, read on every request: a connect-info document
  `{"candidates", "ice_servers", "expires_at"}`. A file that is absent or unreadable is the
  broker being absent.

A candidate whose `host` is a name rather than an IP (a Modal tunnel's `r482.modal.host`, a
relay's hostname) is answered as one candidate per IPv4 address the name resolves to, resolved
within its broker's bound: Firefox ignores a remote ICE candidate whose address is a name, where
Chromium resolves it. A name that does not resolve in the container is kept as the name (it may
name a host only the viewer's machine resolves, such as a remote docker daemon's), and a
malformed one drops that candidate, with a log line, never the answer. Candidates are filtered to guest port 59000, de-duplicated, and spelled with a
lower-case `protocol` (`udp` or `tcp`; the desktop spells it upper-case, the connector
lower-case, and the service compares case-insensitively). `ice_servers` is the brokers' union, passed to the
viewer unchanged, and `expires_at` the earliest expiry. A broker that is slow, unreachable
or refusing is simply absent; with all of them absent the answer is empty lists, which the viewer
reads as "use the server's own candidate". The answer is never written to disk and the
route forbids caching: a relay credential is a bearer token.

The viewer (`frontend/src/webrtc.ts`, `candidates.ts`, `ice_policy.ts`) fetches
`connect-info` before signaling (as the page loads it asks for `/api/state`, `/api/session` and
`connect-info` at once, `startup.ts`, and its first signaling uses that answer unless it is
older than 30 seconds or was asked without the relay servers the request wants; a session asked
for before the stack runs is refused and asked for again once it runs), builds its peer connection with the ICE servers and
`iceTransportPolicy: "all"`, and for every server candidate neko sends emits one copy per
`candidates` entry of the same protocol with the address and port replaced and a distinct
foundation, dropping the original (unless `candidates` is empty). A connection that is not
`connected` within four seconds, or fails later, fetches `connect-info?relay=1`, hands the
servers to the peer and asks neko for an ICE restart (`signal/restart`); the viewer then
remembers `screen:needs-relay` in `localStorage` and fetches with `relay=1` first on the
next load. When the relay attempt fails the same way, the viewer shows neko's JPEG
screencast (`capture.screencast`, 5 fps at quality 60, polled at
`/neko/api/room/screen/cast.jpg`) with input still over the WebSocket, and the strip's row
carries a loud alert ("Low-quality picture: no direct or relay path connected. Retrying.")
with a "Retry now" button. From the screencast the viewer tries WebRTC again on its own,
15 s after the fall, then 30 s, then every 60 s, each time with fresh `connect-info?relay=1`
(the usual cause is a relay credential that was not ready in time); the screencast keeps
showing the Screen until a retry's peer connects. A viewer opened with `strip=off` (the web
client's sign-in frame) waits 3 s, then 10 s, then every 30 s, and tries at once when its
page becomes visible again while the picture is the screencast, since there a fall is most
often the page's own absence. The strip's "Details" toggle opens a
panel over the stage naming the path in use (direct or through a relay, udp or tcp, the
remote address, from the peer's `getStats()`), the endpoints `connect-info` offered, the
relay server count, the Screen's size and profile, and the picture's size, rate, bitrate and
round trip; the viewer also logs one "media path" line to the console per connection.

## The lease

`control.py` holds the lease (spec section 6): `controller` (`human`, `agent`,
`nobody`), the agent holding it, whether the human took control explicitly, a FIFO wait
queue and a resume queue for agents, a 60-second idle TTL on an agent's lease and a
12-second claim window for a granted one. Any human may take control, which preempts an
agent (queued to resume first) or another human; agents never preempt a human and queue;
`reclaim` is the one exception, for an agent the user told to continue. An agent's `handoff`
gives the Screen to the human pinned with no session yet (the human's first input, or Take
control, claims it with the pin kept; the owner may give it back unclaimed) and puts the agent
first in the resume queue, so no other agent takes the Screen while the human does what only
they can. The lease is projected onto neko: `locked_controls` on while an agent holds it, off otherwise, and
the human controller made host with `control/give`. The service's own admin WebSocket
session watches `control/host` and `session/*` so a human taking an uncontrolled Screen
is recorded. The lease is checkpointed to `data/.state/screen/control.json`.

## Files

`data/.state/screen/`: `xorg.conf`, `neko.yaml` (mode 600, this start's passwords and
API token), `pulse.pa`, `session-bus.conf` (the session's D-Bus configuration: the
system's, also listening at `/tmp/screen-runtime/bus`), `control.json`, `modes.json` (the
RANDR modes added this stack
life), `stop_reason` and `stop_cause` (why the stack last ended and what kind of end it was,
shown by the next service life until the next start, since a service restart ends the
stack), `events/screen/events.jsonl` (the
`screen_stopped` events the watcher appends).

## The commands

`uv run --no-sync screen` is the agent-facing command (spec section 17): `run`,
`windows`, `activate`, `shot`, `size [WxH]` (reads the size, or sets it through
`POST /api/screen-size` as the controller's viewer would), `control
acquire|release|handoff`, `open`, `browser open [URL]` (the browser launch path). Its
exit codes are the fleet CLI's: 0 ok, 1 error, 2 preempted (a human has or took
control; end the turn), 3 busy, 4 timed out, 64 usage, 69 no service.

`uv run --no-sync browser` (`fleet_cli.py`, the `use-browser` skill) owns
the browser: `ls [--include-tabs]`, `new [name] [--url]`, `close <name>`, `acquire <name>
[--reclaim]`, `release <name>` (alias `unlock`), `handoff <name> "<reason>"` (alias
`request-human`), against the fleet routes, with the same exit codes. `new` and `acquire`
open the Screen's window minimized through the shell's `open` op and print the
`playwright-cli attach --cdp=` line; `handoff` shows the window, since the human has to
act in it.

## Packaging

The env.d unit `system/scripts/env.d/2000-screen.sh` installs the stack's apt packages
from the pinned snapshot, the pinned neko binary at `/opt/neko/bin/neko` and neko's Xorg
input driver at `/usr/lib/xorg/modules/input/neko_drv.so` (both from the pinned neko base
image, whose driver is built against the same xorg-server the snapshot installs),
Fortress, which moved there from the browser's unit, and the `screen-browser-open`
command with its `x-www-browser` alternative. Until it is satisfied the service
answers `installing`.

The frontend (`frontend/`) is a member of the npm workspace at `system/package.json`,
built into `src/screen/static/` by `npm run build`; its tests run with `vitest run`.

```bash
# Backend, from the repo root
.venv/bin/screen-service

# Frontend
cd system/apps/screen/frontend && npm run dev

# Tests
cd system/apps/screen && uv run --no-sync pytest
```

## Tests

The unit tests run anywhere. `test_screen_integration.py` runs the real stack (Xorg, PulseAudio,
XFCE, neko and Fortress as subprocesses under the service) and skips where the env.d unit has not
installed it; the CI job that runs the suites inside the workspace image fails on that skip, which
is how a missing install is noticed there. To run it by hand in a workspace, quit the Screen first
(the suite needs display `:99`) and run `uv run --no-sync pytest system/apps/screen/test_screen_integration.py`
from the repo root as root.

`test_screen_acceptance.py` is the acceptance test of spec section 20 through the real desktop:
Imbue Studio's Electron app creates a local Docker workspace from this tree (a plain clone of the
committed branch, so commit first), and Playwright drives it over CDP to open the Screen, see a
frame, take control, type into a terminal on the Screen, open the browser launch path with a URL,
close the window with the stack still running, and quit with everything gone. It needs the mngr
monorepo (synced, with Electron installed under `apps/minds`), Docker on this machine, a display
(the Electron window appears on it), a Chromium to show the viewer in (Electron exposes neither the
Screen's nested frame nor a new page to Playwright: the one `SCREEN_ACCEPTANCE_CHROMIUM` names, else
this venv's Playwright build, else the newest build under `~/.cache/ms-playwright`), and, while the
tree pins the private mngr repo (`python3 system/scripts/set_mngr_pin.py --check` says `internal`),
`MNGR_INTERNAL_GIT_TOKEN` in the environment (the read-only credential the image's build then needs
to fetch mngr; the mngr monorepo's `apps/minds/docs/dwt-mngr-pin.md` says where it comes from); it
skips at collection without `MNGR_WORKTREE`, so CI never runs it. Everything it makes is torn down at
the end (the workspace through `mngr destroy`, the app's processes, the throwaway minds root under
pytest's temporary directory), and its screenshots are left under that directory for a look:

```bash
MNGR_WORKTREE=/path/to/mngr uv run --no-sync pytest -q -p no:cacheprovider \
  system/apps/screen/test_screen_acceptance.py --basetemp=/var/tmp/screen-acceptance
```

A cold image build takes a quarter of an hour or more; with Docker's layer cache warm the whole run
is a few minutes of create plus a few of the journey.
