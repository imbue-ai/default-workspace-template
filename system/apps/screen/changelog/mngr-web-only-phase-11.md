The Screen can run in an auth sandbox, the short-lived Modal sandbox the web client signs a workspace in to a service with. The gate, the listen address, the six settings and `?strip=off` do nothing in a workspace, where none is set. The rest reaches every Screen: the phone bar's field and Paste button, connect-info's addresses, what the viewer asks for as it loads, and the modeline below.

- Gate mode. With `SCREEN_OWNER_TOKEN_SHA256_FILE` set, the owner gate takes the place of the request guard: a loopback request under a loopback `Host` is the owner, a GET with a matching `?owner_token=` sets the owner session (`screen_owner_session` and the partitioned `screen_owner_session_partitioned`) and redirects to the same address without the token, and every other request, WebSockets included, needs that session or is answered 401. A request another origin's page made is refused unless it is a navigation, `X-Imbue-Identity` is not read, `POST /api/run` answers loopback alone (403 to a request with the owner session), every response carries `frame-ancestors <SCREEN_FRAME_ANCESTORS>`, and the access log shows the token as `REDACTED`.

- `screen-service --host` (or `SCREEN_LISTEN_HOST`) binds another address, which is refused outside gate mode. `SCREEN_CONNECT_INFO_PATH` names a connect-info file read on every `GET /api/connect-info`, and a candidate named by a hostname is answered as its IPv4 addresses.

- Six settings a sandbox turns on: `SCREEN_FIXED_SIZE` (one display mode that no size report changes), `SCREEN_VIDEO_CODEC=vp8`, `SCREEN_VIDEO_QUALITY=high`, `SCREEN_VIDEO_PROFILE`, `SCREEN_DESKTOP_PANEL=off` and `SCREEN_ICE_LITE=on`. A value the service cannot use stops it at start, and `screen size WxH` exits 1 when the size was not applied.

- The viewer's `?strip=off` turns the control row into a small banner over the stage: the mute control, and the screencast alert and notices while they apply. A press on the banner never reaches the Screen, and a press or key on the stage while another session holds control takes control.

- The phone bar gains a visible text field with Send: what is typed or pasted into it is sent as key presses when it is submitted, and an empty submit sends Enter. It also gains a Paste button that reads the phone's clipboard at the tap and pastes it on the Screen; a browser that refuses the read says so.

- The viewer asks for the state, a session and connect-info at once as the page loads. The Screen requires Werkzeug 3.1 or later.

- A display mode's modeline has the vertical sync width `cvt` gives it for a size that only nearly has one of the standard shapes (1360x768 among them), where it had that shape's.
