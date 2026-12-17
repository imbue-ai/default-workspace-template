# System Interface

The workspace's shell: its window manager and app management. It serves one
document (`/`, the desktop) that arranges windows, keeps desktops, and
manages apps, and it knows every app only through the desktop interface's
contracts: a manifest, a registry row, and the browser-side contract module.
This package imports nothing from mngr or from any app, never runs the `mngr`
binary, and names no app (`test_project_ratchets.py` holds all three).

## Model

The shell speaks the vocabulary of the desktop interface. The spec,
`docs/system/blueprint/desktop-interface/plan-desktop-interface.md`, is the
reference; `contracts.md` beside it holds every route, message, and file
format. In brief:

- An **app** is a supervised program with a manifest (`app.toml`), a row in
  the registry (`data/.state/apps.toml`), and its own browser origin. It is the
  unit you install, stop, start, and share. Its manifest declares **launch
  paths** with documented params: a GET launch path is a page opened with
  the params as its query, a POST launch path (`new` at `/new`, say) is
  posted the params by the shell and answers the page to open; an app that
  declares none offers `open` at its root.
- A **desktop** is a named, shared collection of windows and shortcuts over a
  wallpaper, owned by convention (the multiplayer spec, section 8.1): the
  owner's carry no owner key, a visitor's carry theirs. Everyone sees the same
  desktops and the same windows on them; a signed-in visitor gets a desktop of
  their own, seeded from the first one, the first time they arrive (see "Who
  is here"), and looking at someone else's desktop is switching onto it with
  the viewing chrome on (see "The desktop, the taskbar, and the launcher").
- A **window** is one page of one app on one desktop: the app, the path under
  its origin the page is at, and the title the page last reported. That is
  the whole of what the shell knows about what a window shows.
- A **placement** is where one client keeps one window: its frame in fractions
  of the backdrop, whether it is snapped, maximized, or fullscreen, whether it is
  minimized, whether it is pulled out into a desktop window of the Imbue Studio app's
  own; the order is the stack. A **client** is one person's view of the
  workspace in one browser, with an active desktop. Truth is shared,
  arrangement is scoped.
- A **shortcut** is an icon on a desktop's backdrop that runs one app's launch
  path, in `focus` mode (raise the app's most recent window, opening one only
  when it has none) or `new` mode (always open one). An internal app gets no
  shortcut, and a shortcut a desktop already holds of an app that is internal
  at the moment is not drawn, and is drawn again once the app is an ordinary
  one. A new app built through `build-app` is internal until it goes real, so
  its shortcut is added then.
- Titles come from the pages, icons and launch paths from the manifests, and
  liveness from supervisord. The shell stores no status and no recency of its
  own.

## What the process serves

The `system-interface` entry point (`.venv/bin/system-interface` in the
workspace venv, run by supervisord from the repo root) listens on `http://127.0.0.1:8000` and serves:

- `/` and the SPA catch-all: the desktop, built into
  `imbue/system_interface/static/`; `/assets/<path>` for its bundle.
- On every response, `Origin-Agent-Cluster: ?1` (`documents.py`,
  `attach_origin_isolation`): a browser that honors it draws the shell in a
  process of its own, apart from the apps it frames, whose origins are the
  same site. An app that runs the browser out of graphics memory then
  degrades inside its own window and leaves the taskbar and window frames
  alone. A browser decides this from the first document a tab loads on the
  origin, so the desktop app's proxy and the share gateway send the header on
  the pages they answer on the shell's origin too.
- `/api/health`: `{"status", "is_frontend_built"}`, the probe the update
  apply and the preview flow poll.
- `/recovery/desktops` and `POST /api/recovery/launch`: the recovery page for
  desktops that couldn't be loaded, and the launches it and the rebuild page run
  (see "The recovery page").
- `GET /api/schema`: the OpenAPI document of the shell's routes, built from its
  url map (the app SDK, `imbue.app_sdk`); the manifest's `api_schema_path`.
- `/_static/app_contract.js` and `/_static/context_menu.js`: the browser-side
  contract module and the element context menu module (sources in
  `system/libs/workspace_ui/src/app_contract.ts` and `context_menu.ts`), built
  into this app's static output; every app serves those same files from its
  own origin, since a cross-origin module import carries no cookie and the
  forwarder refuses it. The desktop's own chrome draws the element menu too: a
  right-click the views leave alone opens it, and the entry, shortcut,
  backdrop, and overview thumbnail menus end with its reference rows
  (`docs/system/blueprint/element-reference-menu/`).
- The shell routes of contracts sections 5 and 8: desktops (`/api/desktops`,
  `/api/desktops/order`,
  `.../<id>/settings|wallpaper|delete|shortcuts|shortcuts/move|shortcuts/remove`),
  windows (`/api/desktops/<id>/windows`, `.../windows/<window>/close|location`),
  placements (`/api/placements/<desktop>`), wallpapers (`/api/wallpapers`,
  `/wallpapers/<kind>/<name>`), the per-app Stop, Start, and Quit
  (`/api/apps/<name>/stop|start|quit`), clients (`/api/clients`, the arrival
  `/api/browsers/<browser>/arrive` a page posts first, and
  `/api/browsers/<browser>/client`, which a page whose arrival failed asks
  which client it is), client activity
  (`/api/client-activity`, and the chat app's provider and first-conversation
  reports and the page's own onboarding reports, `/api/provider-activity`,
  `/api/first-chat-activity` and `/api/onboarding-activity`), the inventory (`/api/inventory`), each client's
  pinned-entry presentation
  (`/api/clients/<client>/entries/<app>`), what a client's phone shows
  (`/api/clients/<client>/shown`, which only the phone layout posts, so the
  owner's report also sets the `phone_layout_used` marker), the backdrop size a client's desktop layout
  draws in (`/api/clients/<client>/viewport`), the avatar (`/api/avatars`,
  `/api/avatars/<id>/image.svg|source.svg|icon.png`, `/api/avatar-selection`; the
  registration `POST /api/avatars` is loopback-only), the embedder-message
  relay (`/api/embedder-messages`), and the loopback-only op route
  (`/api/layout/broadcast`).
- Workspace themes (`docs/system/blueprint/workspace-themes/`): the catalog
  with the default the workspace wears (`/api/themes`), the default's route
  (`POST /api/themes/default`), each theme's icons
  (`/api/themes/<id>/icons/<file>`), a desktop's own theme
  (`POST /api/desktops/<id>/theme`), the theme files every app serves from its
  own origin (`/_static/themes/<path>`), and the theme gallery page
  (`/theme-gallery`), which shows every part of a theme. A watch on the theme
  folders and the app manifests says `themes_changed` when the catalog does.
- Keyboard shortcuts (the user-profile-state spec in the mngr repo, sections 9
  and 10): the requester's resolved chords for the shell's own actions
  (`/api/keybindings/me`, the route every built-in app with keybindings
  serves), the catalog the Keyboard shortcuts dialog lists: every app's
  `[[keybindings]]`, read from its registry row so an app that is stopped is
  listed all the same, resolved for the requester (`/api/keybindings/catalog`),
  and the save, reset, discard, and retry flows (`POST /api/keybindings`,
  `.../reset`, `.../discard`, `.../deliver`). A save lands in the profile
  files under `data/system/profile/` (the requester's override file; for the
  owner's "everywhere" save also `unsent.json`, delivered to the account
  through the latchkey gateway's `minds-workspaces-account-settings` verb,
  whose first use files one permission request). Every save, and a watch on
  the account's profile snapshot (`data/.state/profile/account.json`, which a
  client writes through the profile route below), says `keybindings_changed`.
- The workspace routes (`/api/workspace/...`, contracts section 5.7; the code
  is `workspace_routes.py`): the state a workspace owns, read and changed by a
  client outside it where a client used to run a command in the workspace.
  `GET /api/workspace/status` names the version of the checkout, every
  operation the shell has a route for, the template's compatibility number
  (`WORKSPACE_COMPATIBILITY`, raised only by a change an older client could not
  work with), and whether the workspace's boot applied the initial data it was
  handed at create (`initial_data`, read from `workspace_initial_data`); a
  client calls a route only for an operation named there. The
  rest are who the workspace is shared with and which of its apps can be
  shared (`sharing`, `sharing/grants`; the read names a `grants_revision`, and
  a save that names the one it was built on as `expected_revision` is refused
  with `409 GRANTS_MOVED` and the grants as they now stand when another writer
  has changed them since, so that one client's save cannot undo another's),
  the profile snapshot and the user's
  timezone (`profile`, `timezone`), the backups (`backups`, which answers where
  they go, how the workspace's own setup of them stands, how the backup runs
  stand and how often they run;
  `backups/destination`, which names where they go; `backups/credentials`,
  which answers the credentials in use to the owner alone;
  `backups/verification`; `backups/runs`, which asks the backup service for a
  backup now; `backups/settings`, which sets how often backups run;
  `backups/snapshots`, which lists the backups at the destination in use; and
  `backups/export`, where a `POST` reserves the download of one backup and a
  `GET` streams it as a zip), the updates
  (`update`, which answers what an update is doing as the workspace works it
  out when asked, and `update/start|schedule|skip|dismissals|settings`,
  whose writes each answer that state as they left it), and
  what a client with no backend of its own reads from the shell: the two
  suggestion switches (`suggestions`), the workspace's apps with each one's
  icon markup (`apps`), and the image its first desktop wears (`wallpaper`,
  204 when that is the theme's default), and what such a client sends a chat
  (`chats/<chat id>/message`, for the owner alone). The
  update settings name the release channel the workspace follows and when it
  arms its own updates, the workspace's own hours among them, and a start or
  a schedule that names no version takes
  the one that channel is on. What each one does lives in a library
  (`share_grants`, `workspace_profile`, `workspace_backup_setup`,
  `workspace_backups`, `workspace_update_control`). The suggestion switches are the settings of
  whichever registered app names a `suggestion_settings_path`, and the shell
  passes a read and a write there over loopback
  (`shell/suggestion_settings.py`), naming no app. Whether the workspace's
  agents load their provider accounts' cloud connections (`cloud-connections`,
  for the owner alone) is passed the same way to whichever registered app
  names a `cloud_connections_path` (`shell/cloud_connections.py`). A message for a chat is
  passed the same way to whichever registered app names a `chat_message_path`
  (`shell/chat_messages.py`), with the identity the request arrived under, and
  what that app answers is passed back under its status. Whether the first
  run's provider page is still owed is asked the same way, of whichever
  registered app names a `first_run_provider_step_path`
  (`shell/first_run_provider_step.py`), as the shell serves its own page to
  the owner: the page then names that app in a meta tag and covers the
  desktop with its provider page from the first drawing, where it would
  otherwise learn that the page is owed only from a window of that app. A preview shell names
  no operation and refuses every route that changes the workspace.
  `workspace_routes_api.json` beside this file is the description of these
  routes a client is checked against: a test regenerates it from the route
  table and fails when the two differ, and holds it to every copy under
  `workspace_routes_api_frozen/`, so a route a released client calls keeps
  taking that client's requests and answering what it reads.
- The home-screen tile: `/apple-touch-icon.png` and `/manifest.webmanifest`,
  from the selected avatar design and the workspace's name, which also titles
  the page.
- Presence (`/api/presence`, `/api/presence/heartbeat`) and the roster
  (`/api/roster`): who is connected right now, with their identity and
  profile, and everyone who may be here (see "Who is here").
- The show-around tour's record (`GET` and `POST /api/tour`, `{"is_seen",
  "resume_card_id", "is_finished", "is_checklist_offered"}`): whether the tour
  of the desktop (`frontend/src/model/tourCards.ts`) has run in this
  workspace, the id of the card a tour was to resume at (which only a
  release whose tour the agent's reply paused wrote: the page reads past it
  and writes `null`), whether it has nothing left to
  show, and whether the shell has put the onboarding checklist on screen by
  itself. A record written with
  `is_finished` true also sets the `tour_finished` marker (see the state
  paragraph below), which outlives a later record that asks for the tour
  again. Once the agent of a new workspace (one the bootstrap marked with
  `offer_tour` on its first boot) has worked for 15 seconds without a break,
  the page has the onboarding checklist put on screen, once per workspace (so
  the owner has something to try while waiting for a reply): a reply that
  finishes sooner brings up nothing, and the next one waits again from the
  start, so a workspace whose replies are all quick gets the checklist only
  from its desktop shortcut, the launcher or the tour's end. The page's
  `checklist_wait_ms` query parameter sets another wait for that visit. The
  tour's own begin below waits for nothing.
  The tour begins by itself in the checklist's place only when the
  workspace's first conversation ended asking to see what Studio can do and
  the tour has never run; only an older build's welcome offered that pick, so
  today the tour runs from the checklist or the launcher. A tour on screen stays there whatever the agent
  does: the person taking it ends it, with Done or Exit.
  An agent is at work while the avatar's status says so or a page the shell
  frames does (`frontend/src/model/agentWorking.ts`): the status follows
  mngr's agent events, which are prompt only for an agent that reports its
  activity there, and a page says `shell:agent-working {isWorking}` when an
  agent starts or stops working in what it shows. The shell keeps each page's
  last word, and drops it when the page's frame loads again or its window
  goes; a message with no boolean is dropped. Neither the checklist nor the
  tour comes up by itself while a page says the workspace's first
  conversation is still following its script
  (`shell:first-conversation-step {isPending, isTourAsked}`, kept and dropped
  per page the same way), nor before any page has said anything of it since
  the shell's page loaded, for up to 10 seconds
  (`FIRST_CONVERSATION_WORD_WAIT_MS`): the shell hears that an agent works
  sooner than its chat page can say that conversation is under way, and a
  shell with no chat window on screen is never told. When a page says that
  conversation is over, or the wait ends with no page having spoken, the
  shell acts right then if an agent is already at work (the checklist's wait
  starting there), and with the next work otherwise, while a word dropped
  with its page only stops holding it.
  The launcher's "Show me around" row, and a page's `shell:start-tour` (the
  checklist's "Take a quick tour"), run the tour from the first card any time
  on the desktop layout; a page's request is ignored in the phone layout and
  in a pulled-out window. The tour only goes forward: a card has Exit and
  Next, the last one Done alone. Each card is a speech bubble in an outline
  of every hue, turning slowly, with a tail joined to it that points at what
  the card is about; from one card to the next, where motion is welcome, the
  bubble travels to the next card's place and takes its size, the last
  card's words fading out as it sets off and the next card's coming in, with
  the tail and the ring, once it is there. A card holds a title, a short
  description, and what it carries under them: the row of service logos
  (Imbue Studio's own icon set, fetched with the mngr assets), a code that
  opens the workspace on a phone (the shell app's sharing address; a
  workspace with none is told how to get one instead), or a link out with a
  code to follow it from a phone. A
  card the avatar says stands beside the avatar. A card
  about a control of the Imbue Studio chrome asks the chrome to ring it
  (`minds:highlight-chrome`; once the card's bubble has arrived, when it
  travelled there, `frontend/src/model/chromeRing.ts`) and stands under it,
  its arrow at where the
  chrome says the control is (`minds:locate-chrome-anchor`, answered with
  `minds:chrome-anchor-box`; the shell asks about every control as the
  tour's box comes up and every 400 ms while it is up). A chrome that does
  not say, or has not said yet, gets the places of its title bar on a Mac,
  moved left by its own window buttons elsewhere (`guessChromeControl` in
  `frontend/src/model/tourPlacement.ts`); the workspace switcher, which
  follows the account's name, then gets the top-left corner and no arrow, as
  does a control the chrome says it does not show. A card about a
  control in the agent's chat (the model under the composer, the composer's
  "+") has the shell put the window the avatar stands for on screen, in
  front, as it shows, and ask that window's page where the control is
  (`shell:locate-tour-target`, which the app contract answers with
  `shell:tour-target`) as it shows and every 400 ms while it is up. The card
  points at the control and rings it. Until the page says where the control
  is, and while the window is behind the windows in front of it, the card
  stands beside the window, or over its right edge when the window leaves no
  room, and rings the window; with the window not drawn on the desktop
  (minimized, or pulled out), the avatar says the card and nothing is ringed.
  The page records the tour as finished as its last card shows and when Exit
  is pressed, and the owner's page does so for a record that reads seen with
  no tour on screen, when it is a page the tour could begin on (the desktop
  layout, not a pulled-out window). Exit puts the tour away and brings
  nothing up in its place; a checklist the shell has yet to put up comes with
  a later stretch of the agent's work, after the wait above. As the last card shows, the page writes the record and
  then relays `onboarding:show-checklist` to whichever app registered it, so
  the checklist reads its tour item done. The relay asks the shell to start
  the checklist's app first when it is stopped, and to wait for it, so a
  window nobody clicked for never comes up on a stopped app's loading page
  (`ShellState.bring_up_stopped_app`). The page places nothing itself: the
  shell puts the window the relay shows on screen as it does any it opens or
  raises for this client, a new one in front where the checklist's manifest
  says its windows first open (the desktop's bottom-left corner), and one
  already open raised where this client has it
  (`frontend/src/store/tourActions.ts`, and the store's `showRegisteredPage`).
  It comes in front without taking the keyboard from another window's page
  or a field of the shell's own, so somebody typing in the chat keeps typing
  there; with nothing holding the keyboard, its page takes it as any raised
  window's does (the page layer's `leaveKeyboardWhileShowing`).
  The last card stands above the launcher field, its tail at it, which puts
  it over the checklist window while it is up, and rings the field.
  The shell holds the message's type, never an app's name, nothing happens
  when no app registered it, and a relay that fails is logged to the console
  with no notice.
- A window's height drawn to its page's
  (`shell:content-height {height, width}`, the page's content height in CSS
  pixels and the width it measured it at, which a page sends with the
  contract's `reportContentHeight`): a window whose app declares
  `fits_content_height = true` is drawn, while normal, so its content area is
  that tall, keeping its bottom edge and clamped between the minimum height its
  title bar allows and the desktop's (`renderedRect`, which a window is drawn by
  on the desktop and as an overview tile, and sized by when pulled out; a
  desktop's thumbnail sketches each window's stored frame). Nothing is saved:
  the store keeps each page's last size until its window closes
  (`noteContentHeight`) and the chrome height the page layer measures after each
  redraw (`noteWindowChromeHeight`), and leaves the stored frame as the person
  or an op left it, so each window of a client, and a viewer, draws the page at
  its own size. A resize that changes the window's height or un-snaps it (from
  the height it was drawn at), or a size picked from the size menu
  (`setWindowFrame`), is the person's own height, drawn as the frame has it,
  until the page says a new height at the width it said the last one at (its
  content changed; a new height at a new width is the same content rewrapped).
  The store holds that height in memory (`heightsSetByHand`), so a reload draws
  the window at its page's height again. A page in any other window, or a
  message whose height or width is not a positive number, changes nothing.
- A coach card for a page that asks (`shell:show-coach-card`, with exactly one
  place): the page's words (a paragraph per blank line, bold between a pair
  of `**`) and a Got it button, under the control of the Imbue
  Studio chrome it names (`chromeAnchor`), placed as a tour card about that
  control is, which the chrome rings until the card goes, or said by the
  agent's avatar (`target: "avatar"`), beside it with its arrow at it, whose
  window the shell first brings forward. It is drawn in the tour's box: while
  the tour shows nothing, in place of a coach card that is up, and in place of
  the tour's last card, which it closes as Done would. During any other tour
  card it is dropped, and it gives way to a tour that starts. The phone layout and a
  pulled-out window's own shell draw no such box, so a request there is
  dropped. A text that is empty or longer than 500 characters, or a place
  that is not exactly one the shell knows, is dropped. The shell names no app
  here: the words come from the page.
- The WebSocket (`/api/ws`): `apps_updated`, `desktops_updated`,
  `presence_updated`, `roster_updated`, `placements_updated`, `active_desktop_changed`,
  `client_entries_changed`, `avatar_status`, `avatar_selection_changed`,
  `themes_changed`, `keybindings_changed`, and `layout_op` (contracts section
  6); it accepts each client's `client_state` report.

Its state lives under `data/.state/system_interface/`: `desktops.json`, `tour.json` (whether the tour has run, whether it is finished, and whether the checklist has been put on screen), `offer_tour` (the bootstrap's mark on a new workspace, without which neither the checklist nor the tour comes up by itself), `log_owner_arrival` (the bootstrap's mark on a workspace created on a release that logs its owner's first arrival),
`desktop_themes.json` (the workspace's default theme and each desktop's own),
`default_shortcuts_offered.json` (the default shortcuts the shell has
offered), `shortcut_names.json` (what each shortcut's app and launch path were
called while the app was registered), `placements/<desktop>/<client>.json`,
`window_paths/<client>.json` (a client's own paths for independent windows),
`clients.json`, `users.json` (the desktop made for each visiting user),
`visitor_desktops_adopted` (the mark that the visitors' desktops from before desktop owners were given their visitors),
`avatar_selection.json`, `onboarding_facts.json` (the onboarding facts already
written to the log below, so each is written once), and the client-activity
event log (`events/client_activity/events.jsonl`, what `workspace-layout context`
reads). Beside messages and desktop switches the log records every window
opened and closed and input in a window once a minute, each saying whether its
client is the owner's (`is_owner`), and what was done with the
onboarding surfaces: how the show-around tour ran, which entry of the
onboarding checklist was clicked, which tile,
template or app of Getting Started was used, the first run's provider page shown and left, an AI
provider connected or removed (with the account's number among its lane's and
whether its credential is a subscription's or an API key), and which
suggestion of the first conversation was picked, by its fixed id. The shell also writes three facts itself, each
once per workspace: an onboarding item becoming done (`checklist_item_done`,
found as the shell starts, on a change of the registry or of the onboarding
markers, which it watches, and as a client arrives), an app the user built
first registered as one a person can open (`user_app_built`), and the owner's
first arrival (`owner_arrived`, only in a workspace whose first boot left
`log_owner_arrival`; one an update brought to this release never writes it). Those events hold members of fixed sets and
short identifiers only (an app, a card's id, a kind of provider, a count),
never a path, a title, text a person typed, or an account's name
(`docs/system/blueprint/desktop-interface/contracts.md` section 6). Wallpapers are listed from `static/wallpapers/` (bundled) and
`data/.apps/system_interface/wallpapers/` (files the user adds); avatar designs
an agent registers live in `data/.apps/system_interface/avatars/catalog.json`
beside the seven bundled ones (`docs/system/avatar-designs.md`). Presence lives
beside it under `data/.state/presence/` (`--presence-dir`): the per-user files
and the profile cache.

The shell also sets two of the workspace's onboarding markers, the one-way
records under `data/.state/onboarding_activity/` of what the owner has already
done (`system/libs/onboarding_activity`): `tour_finished`, whenever the tour
record is written finished, and `phone_layout_used`, whenever the owner's
client reports what its phone layout shows. A visitor's report sets nothing.
A marker that cannot be written is logged and does not fail the request. The
shell only writes them; what reads them is each reader's own business.

### The desktop model

- **Records** (`shell/data_types.py`): a `Desktop` (name, wallpaper,
  shortcuts, windows, and its owner by convention; the colour and glyph of the
  retired switcher stay in the record), a `Window` (an app, a path
  under its origin, and the title its page last reported; shared), and per
  client a `DesktopLayout` of `WindowPlacement`s (frame in fractions of the
  backdrop, state, minimized, detached; the order is the stack).
- **Pinned windows** (`docs/system/blueprint/pinned-taskbar-entries/`): an
  app whose manifest declares a `[pin]` has exactly one pinned window on
  every desktop, reconciled on every read after the registry is read and on
  every change of the registry's rows, and never closed. With the
  `independent` scope the window's shared path stays its home path and each
  client's own path and title live in `shell/window_paths.py`'s per-client
  file. How a client shows the entry (in the bar or floating, plain or as the
  avatar) is on its client record.
- **The avatar** (`avatar/`): the bundled and registered designs, the
  workspace's selection, the rendered image routes, and the status reader,
  which folds mngr's agents event file and the chats' background task markers
  into a mood (working when any agent but the services agent is running, or
  any chat is busy on a background task that will wake its agent) and pushes
  `avatar_status` on change.
- **State files**: a fresh workspace gets one desktop, `Home`, seeded from
  every registered app's default shortcuts (each `default_shortcut` it
  declares, else, for an app a program runs, its first launch path taking no
  text and no mention, or its first when every one takes one; none for an app
  whose manifest says `seeds_shortcuts = false`, which is in the launcher
  only) on the first read after the registry has been read.
  A default shortcut not yet offered (an app that registers later, or a
  further one an app comes to declare) is added to every desktop once, on the
  registry change and on every read; `default_shortcuts_offered.json` lists
  the `(app, launch)` targets offered so far, so a shortcut the user removed
  stays removed. The same pass drops the shortcuts of an app no registry row
  names (an app a release retired, whose row the update removed), and takes
  those shortcuts off the record so they are offered again if it comes back.
  A client is one person's view in one browser: its record holds its active
  desktop, when it was last seen, and whose it is;
  clients unseen for a while are pruned with their placement files.
  `users.json` holds the desktop made for each visiting user (see "Who is
  here").
- **The pure editor** (`shell/desktop_document.py`): every verb (open, close,
  focus, minimize, restore, maximize, snap, place, detach, reattach, the
  shortcut edits) and
  every geometry rule (cascade, open frame, fit, snap zones, un-snap, the grid,
  nearest free cell, reading order, shortcut placement) as pure functions over
  the records. The rules the frontend also applies pass the shared vectors in
  `docs/system/blueprint/desktop-interface/geometry_vectors.json`. Whose a
  desktop is, and the reorder that moves only the requester's own, are the
  pure functions of `shell/ownership.py`, which the editor stays apart from.
- **Routes** (`shell/desktop_routes.py`): the desktop, window, placement,
  arrival, and wallpaper routes above. A desktop create takes the name
  (the shell picks the rest) and writes the requester's key as its owner
  (none for the workspace owner); `POST /api/desktops/order` lists the
  requester's own desktops in a new order and leaves the others in place,
  refusing an order that is not exactly their own. A placements save carries a save id
  and the stamp it was based on; a save over a newer arrangement is refused
  with 409 and the browser refetches. `GET /api/inventory` is
  `{desktops, apps, clients}`, each `app` carrying its `launch_paths`,
  `default_shortcuts`, and `is_running`.
- **The op route** (`shell/desktop_routes.py`, over the request models of
  the `workspace_layout` library's `ops`): an op is `{op, args, requester}`,
  the requester `{app, marker}` or null; `self` names the requester's app's
  window whose path carries the marker. The document verbs (`open`, `focus`,
  `minimize`, `restore`, `maximize`, `place`, `close`, `navigate`, `load`,
  `show`, the shortcut and wallpaper edits) are applied to the files and
  announced as `desktops_updated` and `placements_updated`; `context` answers every
  client's recent activity, folded from the client-activity log and the live
  socket registrations, and `desktops` and `list` answer the inventory
  document (`GET /api/inventory`'s `{desktops, apps, clients}`);
  `refresh` and `reload_system_interface` reach the browser only as
  `layout_op` messages, and `focus`, `show`, and an `open` that is not
  minimized also send one telling the target client which window they put in
  front.

The backend is the `imbue/system_interface/shell/` subpackage (inventory and
liveness, desktops, placements, wallpapers, clients, users and the request
identity, client activity, the pure desktop document editor, the
routes with their shared helpers, state); the package root holds the process
(`main.py`, `server.py`), the recovery page (`recovery_page.py`), and the update-staleness
check. The frontend
(`frontend/`) is one member of the npm workspace rooted at
`system/package.json`; the design system, the base helpers, and the contract
modules it shares with the app pages live in `system/libs/workspace_ui`, and
`src/relay.ts` is the shell's side of the embedder relay (it forwards the
framed pages' `minds:` messages to the minds chrome unchanged, and hands on
the chrome's messages of types the embed contract does not define, which the
contract's endpoint in `workspace_ui`'s `embed.ts` drops).

A message the shell's page receives, from the Imbue Studio chrome or from an
app's page (`shell:message`),
reaches every app whose manifest registers its type (`[[message_handlers]]`):
the shell's page hands it once to the shell's backend (`POST
/api/embedder-messages`, `shell/embedder_messages.py`), with the client whose
page received it (a chrome message of one of the contract's own types through
`embed.ts`'s observer, any other, such as a notification's `destination`,
through `relay.ts`). A solo page hands on its apps' messages but never the
chrome's, which the main window's page already relays. A `path` handler has the
message posted to the route it named; a `show` handler has the shell build the
page its template names from the message's fields and show it through the op
route's `show` below, in-process; when the handler sets `reload_when_raised`
and the show raised a window already at that page, the shell then refreshes
that window. The page saves a layout change still waiting to be saved (the
raise of the window whose page was clicked) before it hands a message on, so a
window a handler brings forward ends in front of it. A message some app did
not take becomes a notice carrying that app's reason, and a page shown while
the client has only pop-outs open becomes a notice to reopen the main window. The shell's page
announces `reportsChatOnScreen` to the chrome, promising the
`minds:chat-on-screen` a chat's own page sends once its transcript is drawn in
a window on screen, and `reportsProviderChooserOnScreen`, promising the
`minds:provider-chooser-on-screen` the chat root sends once its provider
chooser is drawn there (and that a `minds:focus-chat` with no `chatId` brings
the chat root up, so the chooser can open on a workspace with nothing signed
in before any chat exists), both of which the relay forwards up with the
other `minds:` messages. The second is `true` only when the vendored embed
contract is v16 or later, since an older one drops a `minds:focus-chat` with
no `chatId` before the shell sees it. The shell's page
also opens links itself: it announces `opensLinks` and `opensCustomSchemeLinks`
to the chrome and opens a `minds:open-link` (a popup Imbue Studio turned back
into the workspace) or a
page's `shell:open-link` by the shared link classifier (`workspace_ui`'s
`links.ts`): a `file:` URL as `open:file`, a local URL on an openable app's
`<label>.localhost` (or `<name>.localhost`) host, or else at its registered
backend port, as that app's window (`windowAtLocalAppHost` and
`windowAtBackendUrl` in `frontend/src/model/pageUrl.ts`), any other local URL
as `open:url`, one of this workspace's app addresses (its addresses on the
domain the workspace was last shared under included, read off the apps'
`share_url`) as that app's window, and an external web, `mailto:`, `tel:`, or
custom-scheme (`slack:`) link as `open:web` or `open:<scheme>` (`open:mailto`,
`open:slack`) to the app registered for it, or else outside the workspace: back
to a chrome that says it opens that kind of external link
(`minds:open-external`), else in a new browser tab; a custom-scheme link
facing an older desktop app, which shows a popup of one as an empty window,
opens by navigating the page to it instead. An app's window already
there that the client has popped out is raised in its own window, and one a
link opens while the client has only pop-outs open gets the same notice. An
app that wants a window for what it was told asks the op route's `show`, which
takes the app, a path, the other paths that count as already showing it, and
the pages whose windows it may point at the path, and picks the window itself:
one already showing it (switching desktops if it must), else the frontmost
window on screen at one of those pages (pointed at the path), else the app's
pinned window, else a new one. A pulled-out window it settles on stays out, and
the client stays on its desktop: the shell asks that client's pages to have the
Imbue Studio app raise the window's own desktop window (the window's own solo
page asks too, so the raise works with the main window closed). The shell reads
no meaning into a path's query string. The other ops treat a pulled-out window
the same way: `focus` raises it, and the ops that would move it back onto the
desktop are refused unless forced (desktop contracts.md section 8).

### How the shell learns about apps

The **inventory** (`shell/inventory.py`) watches the registry, probes each
app's liveness (supervisord for rows with a `program`, a TCP connect
otherwise) on a periodic sweep, and pushes the diffed result to every browser
as `apps_updated`. That is all it knows of an app: its row (display name,
icon, launch paths, default shortcuts, launcher rank, message handlers) and
whether it is running.
The page learns the apps from `GET /api/inventory` right after it arrives (one
read for the desktops, the apps, and the clients), so it never draws a
shortcut for an app it does not know; the socket's `apps_updated` (sent on
every connect, and on every change) keeps the list current from then on.
Until that first read answers, a shortcut whose app the page cannot look up
draws faint as "Connecting to the workspace..." and running it says the page is
still connecting; only once the apps are known is a missing app reported as
not registered. The sweep also compares the registry's mtime with the last
read's and re-reads on a change, the backstop for a write no watch event
reported (under gVisor and on lima, a change made outside the sandbox raises no
inotify event in it).

Every registry read is also announced to the minds desktop (`app_announcements.py`):
one `service_registered` event per app whose URL, label, icon, display name, or
`system` or `internal` declaration (which tell the minds Share tab to list the
app under its System group, or not at all) differs from the last announced, and
one `service_deregistered` per app that left, appended to
`$MNGR_AGENT_STATE_DIR/events/services/events.jsonl` in the `imbue_common`
event envelope; the first read after the shell starts announces every app. The
stream is what `mngr forward` and the desktop resolve app origins from, and
they replay it whole each time they attach, so a stream over 5 MiB at that
first read is renamed aside before it and gzipped to
`events.jsonl.<timestamp>.gz` (a name mngr does not replay) on a thread of its
own; the newest three archives are kept. Streams that large were left by the
retired `app-watcher` service, which re-announced every app on each registry
rewrite. A preview shell announces nothing, since its registry is a copy.

The shell also owns each stoppable app's process (`shell/app_lifecycle.py`,
the stop-when-no-windows spec): an app whose manifest declares
`stop_when_no_windows` is stopped once no window on any desktop has shown it
for a minute (only once someone has visited the workspace, and never, unless it
is internal, while a per-app share grant names it, since such a visitor reaches
the app without the shell: `shell/share_grants.py` reads
`data/.secrets/share_grants.toml`), and while any stoppable app is stopped the
shell holds its port (`shell/port_parking.py`), so the first request for the
app starts it again and is answered with a loading page that reloads into the
app. "Quit <app>" on the window menu (`frontend/src/views/WindowMenu.ts`)
closes every window of the app and stops it at once; critical apps offer
nothing there and are never stopped or parked.
The stop and start routes remain for agents. A framed page reaches the shell only
through the contract module (`shell:open`, `shell:focused`, `shell:location`,
`shell:capabilities`, `shell:start-with-text`, `shell:ask-agent`,
`shell:report-bug`, ...); a page that reports the path it is showing gets it
stored on its window and reopens there, one that declared `navigation`
is sent `shell:navigate` when an agent points its window elsewhere, and one
that declared `closeChord` keeps its window on the close chord (it is only sent
`shell:close-request`; the browser closes one of its own tabs that way).

### Who is here

Every request that reaches the shell carries the requester's identity in the
`X-Imbue-Identity` header, stamped by whichever proxy admitted it -- the local
`mngr forward` or the share gateway (the header contract is in
`system/services/share_gateway/README.md`): `owner`, on a shared
workspace the account's `user_id` and `email`, and for a visiting agent its
`agent_id`, `agent_name`, and `granter`. A present header that does not
parse is refused with 400 on every route; only a missing or blank one reads as
the owner of a workspace that has not shared, and only from loopback under a
loopback `Host`, since the workspace's own browser is on loopback too; a
request a browser marks as a page of another origin's is refused with 403
before any route runs, other than a GET or HEAD navigation, the two browser-side
modules served to other origins on purpose, and the workspace routes
(`/api/workspace/...`) for the hosted web client's page, which is admitted to
them when the share gateway marks the identity `is_from_web_client` (the
request guard every app installs, `imbue.app_sdk.request_guard`). Nothing more: what to call an
account and what it looks like is its profile, which the shell fetches from
imbue_cloud (below). The shell page posts `/api/presence/heartbeat` every 30
seconds while the tab is visible, once immediately when it becomes visible,
and nothing when it goes away, carrying how long ago the page last saw
keyboard or pointer input (an age, never a moment by the page's own clock: the
shell stamps it, so a skewed clock pins nobody active or idle). The page sends
nothing about who it is; the heartbeat's answer
is the requester's own identity record and the participant key its entries
carry (the multiplayer spec's section 4.1: `user:<user_id>`, or `owner` for
the owner of a workspace that has not shared, who reveals no account until
they share), which is what the account affordances render. A visiting agent
never heartbeats (its presence is the gateway's last-seen record); its
request answers 204.

Each person has one file, `data/.state/presence/users/<id>.json` (`<id>`
their user id, or `owner`), holding their identity snapshot (`user_id`,
`email`, `owner`, `first_seen`) and the newest input time a page of theirs
reported (`last_input_at`), written on first sight and rewritten when any of
those change; a heartbeat just touches the file's mtime. A person is
connected while that mtime is within 70 seconds (two missed heartbeats plus
slack), and the mtime is their last seen; they are active while their newest
input is within 60 seconds and idle otherwise. Files are never removed:
whoever is not connected is still the record of who was last here, and when.
Apps read the directory the same way. The shell sends the connected set on
every WebSocket connect and pushes `presence_updated` -- one entry per
account, however many tabs; the `owner` record names none and is left out --
when a heartbeat brings someone in and, from a sweep every 10 seconds, when
someone's heartbeats have stopped. The taskbar's tray draws the roster (below)
rather than the connected set: one picture per person, faded while they are
away, the viewer's own entry last, the own entry being the one whose
participant key the heartbeat's answer names. A changed name or profile picture
reaches the tray through the profile cache (below) within five minutes. A
visitor granted a single app never loads the shell and so never appears: they
are in one app, not in the workspace.

**The roster.** Everyone who may be here, whether or not they are, is the
roster (`roster.py`; `GET /api/roster`, and `roster_updated` on the socket on
connect, with every `presence_updated`, whenever a heartbeat moves a person's
newest input time, and whenever one of its files changes -- a burst of file
events announced once, a second later, and a document equal to the last one
pushed never pushed again): the owner first, then every account the workspace-level grants of
`data/.secrets/share_grants.toml` name, then every account a workspace-level
domain grant admitted (a domain grant names nobody, so these are the presence
records whose email's domain the grants still name; their entries are marked
`is_admitted_by_domain`, and a revoked domain takes them off the roster), then
every invited email still in the grants (but for an address a person already
listed carries, such as the owner's own, which Imbue Cloud grants a new
workspace to), then every visiting agent of
`data/.secrets/agent_access/grants.toml` (both documents parsed by the
`share_grants` library the gateway parses them with), and the workspace's own
agent last, named after the workspace and pictured by the selected avatar.
Each entry carries its key, kind, name, picture, email, the handle it is
mentioned by (`@agent` for the workspace agent, reserved first; a later
collision gets `-2`, `-3`, ...), its colour (one of eight, by the key's hash),
and whether it is here: a person by their heartbeats, a visiting agent by the
gateway's `data/.state/agent_access/last_seen.json`, under the same 70-second
window. A person is named from their profile, else what their last arrival
recorded, else what the Imbue Studio desktop recorded of them when it granted
them (`data/.secrets/share_identities.json`, written beside the grants with
every save: the email and display name each granted account id resolved
from, which is how someone granted but never yet here gets a name rather than
their id), else their email's local part, else `Guest`. The apps read the
roster from here rather than from its files: it is the one place names, keys,
and handles are decided.

**Profiles.** A user's display name and profile picture come from imbue_cloud,
not the header: the shell (`profiles.py`) fetches `GET {broker_url}/users/<user_id>/profile`
(public; `{"user_id", "display_name", "profile_picture_url"}`) with a 2 second bound,
where `broker_url` is `SHARE_BROKER_URL` in `data/.secrets/share.env`, the
file the Imbue Studio desktop writes while the workspace is shared (read fresh on
every miss; no file means no profiles). Each answer, and each failure, is
cached for 5 minutes under `data/.state/presence/profiles/<user_id>.json`, so
a connector outage costs one failed fetch per user per 5 minutes and no
request ever hangs or fails on it. The roster and the presence listing never
wait on the connector at all: they answer from the cache as it stands, a stale
entry included while the workspace is still shared, fetch what is missing or
stale on one background thread, and announce the roster and the connected set
again when that changed what the cache answers. The profile rides on each
present user over the wire (`display_name`, `profile_picture_url`, null when
there is none) and names a visitor's desktop on their first arrival. The
picture itself is served from the shell's own origin, since the pages' content
security policy admits no outside image: the roster points at
`GET /api/roster/<key>/picture?v=<version>`, which fetches the bytes once from
the profile's URL (5 second bound) and keeps them under
`data/.state/presence/profiles/<user_id>.picture.json` until the profile names
another URL (a fetch that fails is remembered there for the same 5 minutes, so
a dead picture host costs one fetch per person per 5 minutes too); `v` is a
digest of that URL, so a newer picture is a newer address
and an answer under the current version is cached by the page for good (one
under an older version, or none, is the same bytes uncached).

The same header decides where a page lands. A shell page posts its arrival
(`POST /api/browsers/<browser_id>/arrive`, which also answers which client the
page is: one per person in a browser) before it reads the inventory
(`GET /api/inventory`: the desktops, the apps, and the clients in one answer,
so the seeded desktop is in it). The
owner, and any request without a user id, land on the client's recorded
desktop, else the first. A signed-in visitor would otherwise land on the
owner's desktop and open and close the owner's windows, so on their first
arrival the shell makes them a desktop named after them (their profile's
display name, else the email's local part, else `Guest`, made unique; the
profile is resolved before the arrival takes the state lock), seeded from the
first desktop: its shortcuts, its wallpaper, and a new window at the path of
each window open there. It is remembered in `users.json`, every later client
of that user lands on it, a returning client keeps the desktop it was on, and
if it has been deleted, or the
desktop under its id is no longer theirs (a desktop the owner makes later can
take a deleted one's id), the next arrival seeds another and says so. Every
desktop stays shared and reachable from everyone's launcher; there is no
private mode. The seeded desktop is written with the visitor's key as its
owner (the multiplayer spec, section 8.1), so their card and their overview
list it as theirs (a shell older than desktop owners seeded it with none, so
the first start of a newer one gives each ownerless desktop `users.json`
records for a visitor that visitor's key, and marks it done in
`visitor_desktops_adopted`); a desktop whose owner has since left the grants
is left behind, listed in the owner's overview under "Left behind" so it can
be viewed and deleted.

### The desktop, the taskbar, and the launcher

The backdrop shows the active desktop's shortcuts and windows; each window is an
iframe of an app page under a title bar with the window menu, Refresh, and "Chat
about this app" on the left while it is focused, the page's title centred, and
the window controls on the right. An app's manifest may change that with its
`[window]` table, each setting on its own: `title_bar = "compact"` gives a small
panel's bar, its icon and title at the left, then the window controls, no window
menu or Refresh, and under the standard theme no rule under the bar, and lets
the window shrink below the usual minimum size; `can_maximize = false` leaves
out the maximize control, and any way to maximize, snap, or go fullscreen;
`fits_content_height = true` lets the page set the window's height; and
`opens_at`, `open_width` and `open_height` say where (along the cascade, or in
the backdrop's bottom-left corner) and at what size in pixels a window first
opens for a client that has not placed it (`open_frame` in
`shell/desktop_document.py`). The onboarding checklist declares them all.
A preview frame's registration gives its row `title_bar = "preview"`: the
standard bar in the frame's pale warning colour with no rule under it, and a
dashed outline the size of an app tile where the icon would be, in the bar
("Sketch: [outline] Book Tracker") and wherever else the window is drawn by its
icon. Beside the outline everywhere but the bar the title's kind is left out
("[outline] Book Tracker"), since the outline says it; a screen reader still
reads it (`views/windowName.ts`).
The taskbar shows the launcher field, the overview button, one entry per window
of the active desktop, and the tray. A pinned window's entry is a plain entry
like any other window's, except that its Close closes the window for this client
alone (minimized, and the entry out of this client's bar until something shows
the window again); the entry's context menu moves the app's creature -- the
workspace's avatar, docked in the tray by default -- between the tray and a spot
floating above the windows, and opens the avatar chooser. While a page says it
draws the agent's character itself (`shell:avatar-hold {isHeld}`, kept and
dropped per page like `shell:agent-working`), the floating avatar keeps its
place unseen. A page's `shell:avatar-flight {box}` (the chat's
first-run welcome ending) has the shell draw the character over the desktop
where the page drew it and fly it into the floating avatar, which lands with a
small squash (`frontend/src/views/AvatarFlight.ts`, `geometry/avatarFlight.ts`). The
shell answers `shell:avatar-flight-taken {isTaken}`, and the page finishes on
its own when the answer is no: the page hidden or covered, the avatar docked in
the tray or drawn as an image design, the box off screen, or a flight already
under way. Shortcuts are added, moved, and removed on the backdrop.

**Desktops** (the multiplayer spec, section 8; `frontend/src/views/Overview.ts`,
`model/Ownership.ts`). The overview button (four squares, "Manage Desktops")
opens the overview over the backdrop: the active desktop's windows as live,
inert tiles scaled into a grid (the live-page layer lays each window's page
over its tile; a minimized window's tile is faint), a click raising one, and
below them one thumbnail per desktop the viewer owns, drawn from its wallpaper
and this client's placements of it, the active one outlined. A click switches,
a double-click on the name renames, a drag sideways reorders (`POST
/api/desktops/order`), a right-click offers "Delete desktop...", confirmed in
place and refused for the last desktop, and the plus makes "Desktop N" with
the seeded shortcuts, owned by the viewer. The owner also sees the desktops
left behind by people no longer in the roster, after a thin rule. Escape or a
click on the bare backdrop closes it. The backdrop's own context menu offers
"New desktop", "Show all desktops", "Change wallpaper...", which opens the
wallpaper chooser (`WallpaperChooserDialog.ts`, what the settings dialog
became: a desktop's colour and glyph are no longer shown or edited), "Change
theme...", which opens the theme chooser (`ThemeChooserDialog.ts`), and
"Keyboard shortcuts...", which opens the viewer's keyboard shortcuts
(`KeyboardShortcutsDialog.ts` around `KeyboardSettingsSection.ts`; the
user-profile-state spec, section 10.3). A person's
tray card lists the desktops they own, and a click on one of somebody else's
*views* it: the client switches there with the viewing chrome on, an outline
in the owner's colour around the whole desktop, the taskbar included, and a
chip in that colour with their picture, "<Name> · <Desktop name>", and "Stop
viewing" in place of the tray, the overview button hidden meanwhile (and the
backdrop menu's "Show all desktops" disabled). Stop viewing goes back to the
desktop the window came from, else the viewer's first, else the desktop the
shell seeds for a visitor who has none left; when none of those is somewhere
else to go, a toast says the window could not leave, and why (the shell did
not answer, or the viewer has no desktop of their own to go to). A viewed
desktop is shown as its owner has it, live: the layout read is the owner's newest
client's written one (`?of=owner` on the placements read), refreshed on every
`placements_updated` push for the desktop and by a slow backstop poll, and it
is read-only from every side -- the desktop's stage (the wallpaper, the
shortcut grid, the windows, the pages host) is `inert`, so nothing
on it takes a press, a key, or focus and Tab reaches nothing inside it; the
taskbar's entries mirror theirs without acting; the backdrop menu keeps "New
desktop" and "Keyboard shortcuts..." (the viewer's own wherever they are) and
disables "Change wallpaper...", "Change theme...", and "Show all desktops";
the launcher's launch, window, and free-text rows stand down with
"Stop viewing to open things here"; every change the store could still make
(shortcuts, wallpaper, theme, launches, the app chat, closing, raising,
minimizing, restoring, resizing, navigating, a bubble's chat) is refused with
one "Stop viewing first" note per gesture, and a viewed page's focus report
raises nothing; the owner's layout is reloaded whole on every read, so nothing
that slipped through outlives the next poll; and nothing a viewing window
holds is saved as the viewer's layout. The overview never opens while viewing,
and one opened before the first heartbeat answered closes when the answer
lands. The shell greets a page again when it says what it can do
(`shell:capabilities`), so a terminal learns it is viewed before its frame's
load and attaches as a viewer from the first moment. When the viewed desktop
is deleted the window lands on the desktop it left for it, else the viewer's
first own desktop, else -- a visitor with none left -- the desktop the shell
seeds when they arrive again, the letterbox and the way back cleared; Stop
viewing with nowhere to go arrives again the same way. The phone layout never
views: a phone-width window whose active desktop is somebody else's lands on
one of the viewer's own. On every other client the owner of
a desktop somebody else is on wears a ring in their colour in the tray, read
off the clients and the desktop moves the socket announces; a move by a client
the last read did not list, a change in who is here, and the shell's
`clients_updated` (a window's socket registered its client or closed, a
stale client pruned) read the clients again, so the ring follows a viewing window that closes while its
person stays connected elsewhere.
The launcher's window rows name the owner of a desktop that is not the
viewer's. The phone layout offers no overview.

**App chat** (the multiplayer spec, section 9; `frontend/src/views/TitleBar.ts`,
`store/DesktopStore.ts` `openAppChat`). Every window of an app that is not
internal carries "Chat about this app" (a speech balloon) in its focused title
bar, the chat app's windows included, except under the compact title bar, which
draws none. It runs the first launch path of the machine that declares
`app_params` (the chat app's `app-chat`, which names the window's app and its
display name in the params the path declares) through the launch route's `show`
target: the shell shows the answered page as the `show` op would (a window
already at the path raised, else the pinned window pointed at it, else a window
opened) and lays the two windows out for this client, the chat snapped to the
half of the backdrop its frame's centre was already on (the right when it is
minimized or was never placed) and the app's window to the other, the chat on
top (a window whose app declares `can_maximize = false` keeps its frame and
state, and the other still takes its half); the pinned window's own balloon,
whose show navigates that very window, lays nothing out, and neither does a show
whose window, or the window beside it, is pulled out into a window of the
chrome's own. The chat app answers the chat about the app: the one labelled
`app_chat` with the app's name (so a renamed app keeps its chat), else the one
titled "<App display name> Chat", made with both on the default provider when
there is none (so the chat app's own windows open "Chat Chat"), with a pending
intake whose `hint` the chat root puts on the composer as its placeholder, "How
do you want to change <App>?", and focuses. A page's ask (`shell:ask-agent`, `store/DesktopStore.ts` `askAgent`;
a failure's "Ask an agent to fix this" sends it) reaches that same chat. The
shell writes the message the agent reads, the one place that does
(`assistRequest`): `/assist `, so the agent runs the workspace's assist flow,
then the app and the window the ask was pressed in, then the ask's text. For a
page in a window of an app that is not internal, the shell runs the first
launch path of the machine that declares `app_params` and a `text_param` (the
chat app's `app-chat` again) with the app's name, its display name, and the
ask's message in that `text_param`,
through the same `show` target beside the page's window, and the chat app sends
it to the chat about the app as a message (making that chat with it when there
is none, and sending it to the main chat when that chat cannot take it). With
no such launch path, an internal app, no window (an ask of the shell's own that
is about no app), or an ask sent with the `main-chat` delivery, the ask runs
the primary free-text row instead, as `shell:start-with-text` does; the `draft`
delivery leaves the message unsent in a chat's message box. The shell's own
"Ask an agent to ..." buttons follow the same rule (`askAgentAbout`), each with
a task `agentFixTask` words (what the person was shown, the details, and what
to do): one about an app (a stopped app's "Ask an agent to start it", an app
that couldn't start's "Ask an agent to look at it") goes to the chat about that
app, beside the app's window when it is pressed in one and wherever the `show`
target puts it when it is pressed in a toast; one about no app (the update
notice's "Ask an agent to finish it") runs the primary free-text row, and so
does a full disk's "Ask an agent to free up space" whatever it is about, since
a new chat needs disk. Where the app an ask would go through is the app the ask
is about (the chat app, stopped or unable to start), no agent can be asked, and
"Report a bug" is offered in its place. The shell names no app in any of this.

**The tray** (the multiplayer spec, section 6; `frontend/src/views/SystemTray.ts`
and `views/tray/`) is where the people and the agent live: the share button (a
dashed circle with a plus, drawn only under an Imbue Studio chrome that has said
what it can do, which it asks to open the share panel on the whole workspace
through `minds:open-share-settings` with no service named), one 32px picture per
roster entry in roster order (a profile picture, else a monogram on the person's
colour; a dashed envelope for an invited email; a monogram tile for a visiting
agent; a neutral silhouette for the owner of a workspace that has not shared;
faded while the entry is not here; stacked from four entries on, each
tucked under the one before it, spread while the pointer is over them; hopping
once when it arrives and when it says something), the viewer's own
picture, and the agent's avatar at 36px in its mood, attending while the pinned
chat window is focused -- the one creature's docked home, not drawn while this
client floats the avatar over the windows instead. Hovering
an entry for 180ms opens its card above it: a person's shows the picture, the name
("(you)", "(owner)"; "You" for the owner of an unshared workspace), the status
line ("Active", "Idle · 4m", "Offline · last seen 3h ago", "Invited"), what they
are looking at (the window at the top of the stack on the active desktop of
their newest client, read from `GET /api/clients` as the card opens), and their
desktops (every desktop is the owner's until the desktops phase gives them
owners), with "New desktop" on your own; a visiting agent's shows its name,
"Visiting agent", and the status line. The agent's card shows the face, the
workspace name with a pencil that opens the avatar chooser, "Working" or
"Idle", and the chats under "Working on" (status working or background) and
"Needs you" (attention), a click showing that chat through the same
`minds:focus-chat` relay the Imbue Studio app's notifications use. Clicking a
person drafts a mention of them (`@<handle> `) through the first launch path of
the machine that declares a `mention_param` (the chat app's, into the Lounge),
into its pinned window on this desktop when there is one; clicking the agent
puts the avatar's pinned window on this desktop on screen on whatever chat it
holds (restored, raised, or its pulled-out window shown, never put away), and
only with no such window runs the primary text action with nothing to send,
which opens the main chat; clicking your own picture does nothing. The shell
names no app in any of this.

The chat app feeds the tray over loopback: `POST /api/bubbles` with every message
somebody sends, every post the agent makes into a room, and every notification a chat
sends the user (`{"speaker", "chat_id", "chat_title", "text", "message_id", "mentions",
"kind"}`, `kind` being `message` or `notification`), which the shell broadcasts as
`bubble` to every window but the speaker's own clients (the clients whose records
carry the speaker's key; the owner's under either of their keys, the account's or
the synthetic `owner`, whichever the bubble carries; a window looking at the
bubble's chat drops it on receipt unless it mentions the viewer); and
`POST /api/chats-activity` with what every chat is doing (`{"chats": [{"chat_id",
"title", "status", "kind"}]}`), kept and broadcast as `chats_activity`, and sent on
connect once reported. Every `bubble` hops its speaker's entry, but only a
`notification` or a message that mentions the viewer raises a speech bubble. A speech
bubble is a rounded card hanging above the tray with an arrow at the speaker's entry,
holding what was said, a dismiss X, and a click that opens the chat it was said in; it
lives five seconds after its last change, a person's new message replaces their bubble,
the agent's new bubble within its bubble's lifetime is appended (folding past three lines into "and N
more"), bubbles of different speakers stack upward in arrival order, and a mention
of the viewer wears an accent border and stays until dismissed or its chat is
opened (`model/Bubbles.ts`, a pure reducer; the timers are the store's).

The launcher is a text field ("Open an app or send a message") and the menu it
opens above itself (`frontend/src/views/LauncherMenu.ts`, its rows computed by
`reducers/launcherRows.ts`). The rows: one per launch path of every
non-internal app, the apps that declare a `launcher_rank` in their manifest
first in rank order and the rest after them; while typing, one per window of
every desktop (by title, the active desktop's first; choosing one switches
desktop and raises it); and at the foot the free-text rows, one per launch
path that names a `text_param` or a `draft_param`, which run that launch path
through the shell's launch route (`POST /api/desktops/<id>/launch`) with the
typed text as the param (`model/launch.ts`): a GET launch path opens at its
path with the params as the query, a POST one is posted the params (and the
client id, desktop id, and window path as its envelope) and opens at the page
it answers. The first free-text row is the primary action (Enter with no other
row highlighted) and the second the secondary (Ctrl+Enter, Cmd+Enter on
macOS); a free-text row of an app with a pinned window points that window at
the page rather than opening a new one (this client's view alone when the
window is independent), and a text whose encoded GET path would pass the
window path bound is disabled with its reason. One row is always
highlighted; the arrows move it, hovering moves it, Enter or a click runs it,
and a run closes the menu and clears the field. A free-text row's text stays
in the field, read-only beside a spinner, until the shell has taken it: a
launch that failed before any app took it (no answer, a gateway's bare `502`,
`503` or `504`, or the shell's `502` for an app that refused the connection,
could not be woken, or answered `503`) is asked again for up to a minute, as a
workspace that was just started draws its desktop before every app is ready,
and after any other failure, or that minute, the toast says why and the text
is still there to send again, the field's Enter being its Try again. An app
that took the text but whose window could not be opened did get it: the field
lets it go, and the toast says the message was sent. A framed page starts a chat
without naming the chat app through `shell:start-with-text`, which the shell
answers by running the primary free-text row (the Getting Started app's
intents and templates use it) and then
telling the page how it went with `shell:start-with-text-result`, asks an
agent about its own app through `shell:ask-agent` (see "App chat" above; a
failure's "Ask an agent to fix this" uses it), which the shell answers with
`shell:ask-agent-result` (the chat's window opened, or the failure, which
the shell toasts itself, with "Draft it in a chat" and "Report a bug" where
it owes help; no page draws it),
and drafts a text into the chat on screen through `shell:draft-text`, which the shell answers by running the pinned
app's launch path with a `draft_param` into the pinned window, as the avatar
dialog's "Design your own..." does (the element context menu's "Explain..."
uses it). The shell names no app in any of this. A
fresh install lands on its `Home` desktop with the welcome chat in the chat's
pinned window, which a client that has never placed it first sees centred over
most of the backdrop, and no larger than 1400 by 1000 pixels on a large one
(`pinned_window_frame` in `shell/desktop_document.py`, from the backdrop size
the client last reported). Getting Started opens at the cascade, as the window
of any app that declares no open frame does.

A refused operation (an open, a close, a shortcut move) says so in a toast at
the foot of the screen (the shared toasts of `system/libs/workspace_ui`) rather
than a browser alert. A failure that owes the person help (one the server did
not explain, or wrote a sentence about without calling it routine), and a
refusal that leaves the person unable to do what they meant to (an app that
couldn't be found, a launch path an app no longer offers), offers an agent,
decided in one place (the store's notice builder): "Ask an agent to fix this",
asked in the chat about the app when the failure is the app's (a launch it
answered with an error, a quit, a message it refused), else in the main chat,
with the failure's sentence and details as `agentFixTask` words them; a full
disk offers "Ask an agent to free up space" instead, whose task says so. No
help is owed where the shell recovers by itself (a gone window or desktop,
which it reads again), for a deliberate rule, for an app still starting, or for
a request nothing answered. "Report a bug" stands in for the agent only where
none can be asked: the ask would go through what failed (a failure of the app
agents are asked through, Chat on a stock workspace), or no app that takes one
is known (the workspace has none, or the app list has not loaded). It is
offered whenever the Imbue Studio chrome says it opens one, decided as the
toast draws, and the report it opens carries the toast's sentence and details
(`minds:open-help {errorDetails}`); the shared failure state below does the
same, and so does a
page's `shell:report-bug` with the failure the page sent. Only built-in apps
(`system = true` in `app.toml`) get it: a user's own app's page is told
`canReportBug: false` and its `shell:report-bug` is dropped, and a note about a
launch such an app refused or could not answer offers no "Report a bug"
(`DesktopStore.isBuiltInApp`, `canReportBugFor`). A send from the
launcher that Chat itself refused, whose field keeps the typed text, also
offers "Open Chat", where the person can send it themselves. "Ask
an agent to ..." and "Report a bug" leave their toast up; Try again takes it
down. Pressed, an "Ask an agent to ..." button reads "Asking an agent…" and
takes no second press until the agent's chat is on the desktop, and its toast
goes then (`askOnce` answers the hand-off as delivered). An ask that
fails leaves the toast it was pressed in up and is told in a toast of its own, which offers no second ask: where the
failure owes help it offers "Draft it in a chat", which leaves the same request
unsent in a chat's message box for the person to send, beside "Report a bug".

A failed action (a dialog's Save, a wallpaper pick, a change to the keyboard
shortcuts, a press on the update notice, a launch) is that toast, made to stay,
with its details and remedies; one raised while its dialog is still open offers
no Try again, the dialog's own button (or the wallpaper chooser's tiles) being
right there. A value out of range stays under
its field. A render that failed shows `workspace_ui`'s shared failure state in
its place instead: a window whose app couldn't be found (with Close window),
the keyboard shortcuts, the avatar designs, the wallpapers or the themes that
couldn't be read (in their dialogs), and the theme gallery page (each with Try
again). Its remedies ask through the store's
`failureConnection`, in the main chat, a refused ask toasted as a page's is.
Until the page's startup reads answer (which client it is, then the desktops
and apps) it shows a spinner, and once one went unanswered and is tried again
on a timer, "The workspace is not responding right now. Trying again…" under
it, in the same failure state, with "Report a bug" after a minute where the
chrome opens one (`views/BootNotice.ts`); no agent is offered, the ask going
through the workspace that is not answering.

### The phone layout

A phone-sized viewport (at most 500px one way and 1000px the other) gets the phone layout
(`frontend/src/views/phone/`, `docs/system/blueprint/desktop-interface/plan-phone-interface.md`)
over the same store: a bar of home, a pill naming what is on screen, and the
chat's control, the workspace's avatar, which shows the chat and, pressed again,
goes back to what was on screen before it (with no chat window to show it
launches the chat app, and in a workspace with no chat app opens the start sheet);
a home grid of the apps on the first desktop's wallpaper; a windows sheet listing
every desktop's windows, what this phone showed first, led by a row that opens
the start sheet; and a start sheet that is the launcher's menu made tappable.
Under a chrome it says whether the chrome's title bar is wanted
(`minds:titlebar-wanted`): on the home grid, and not while a window fills the
screen. It shows one window at a time and writes no
placement for it, so a laptop sees nothing move: what it shows is recorded as the
client's `shown_history`, where a reload lands. Every window it opens goes on the
first desktop, placed minimized for itself alone, and it follows the `show`,
`open`, and `focus` ops an agent aims at it. Only the shown window's page and
the pinned chat window's are mounted (`pages/livePages.ts`, the `shown` mount
policy).

One phone-sized viewport keeps the desktop: on a touchscreen, a desktop-sized
page that became phone-sized by getting shorter at the same width is a page
whose soft keyboard came up (a browser that resizes the layout viewport for it,
as on an unfolded foldable in desktop-site mode), and switching layouts there
would unmount the page being typed into. A turn, a change of width, and any
change of a mouse-driven window are judged by size alone (`followRenderModes`
in `frontend/src/theme/metrics.ts`).

## Running and developing

```bash
# Backend, from the repo root (the registry path and the state directory
# default are relative to it; run elsewhere, the shell finds no registry and
# lists no apps)
.venv/bin/system-interface

# Frontend (with hot reload)
cd system/apps/system_interface/frontend
npm install
npm run dev

# Build the bundle into imbue/system_interface/static/
npm run build
```

The build's `postbuild` step stamps the output with three `git rev-parse`
tree hashes (this frontend directory, the shared `system/libs/workspace_ui`,
and the workspace's `package-lock.json`), each as *committed*, not as the
files just built. The update apply compares that stamp against the merged
tree, so commit before building a bundle that will be handed to the apply.

The frontend styles in the markup: Tailwind utilities over the design system's
tokens (`system/libs/workspace_ui/src/tokens.css`, exposed by `base.css`), with
the shared components for repeated looks; see `docs/system/design-system.md` and
[`frontend/style_guide.md`](frontend/style_guide.md). The template's own apps
are held to it by the design check; a user who wants their interface restyled
gets that, tokens or not.

## Driving the desktop from an agent

An agent inside the workspace arranges the desktop through
`uv run --no-sync workspace-layout` (`context / desktops / list / load / open / show / focus /
minimize / restore / maximize / place / close / navigate / refresh / shortcuts /
shortcut set / shortcut move / shortcut remove / wallpaper`), which names apps
and windows (desktop-interface contracts.md section 8):

```bash
uv run --no-sync workspace-layout desktops
uv run --no-sync workspace-layout context
uv run --no-sync workspace-layout open files --path /home/user/workspace/data/notes/ --desktop Research
uv run --no-sync workspace-layout open terminal
uv run --no-sync workspace-layout place self --state snapped-left
uv run --no-sync workspace-layout navigate win-0123456789abcdef /other/
```

The document ops are applied by the shell to the desktop and to the target
client's placements and announced as `desktops_updated` and
`placements_updated`, so an op lands whether or not a browser is connected.
Every op targets exactly one client (`--client <id>`, else the client that last
messaged the requesting agent while it is connected, else the one connected
client (when a client messaged, only if it is the same user's), else that
messaging client though it is not connected; refused with the clients listed
otherwise); `--desktop` edits that desktop and switches the client to it; `open`
opens a window at `--path` or at a launch path
(`--launch`, `--param`; a bare URL is the browser's `new`; a POST launch path
is posted the params for the page it answers), minimized with
`--minimized` or beside a window (`--beside [window]`, bare the caller's own
chat), which is moved across only where it has to be and never resized unless
it is over half the backdrop wide, and prints the window's id;
an `open` with no client to target still writes the window, unplaced. A close
is posted to the app's registered `window_closed_path`, when it has one, so an
app whose resources live as long as their windows (the terminal, the browser)
can collect at once (`docs/system/specs/window-bound-resources.md`). Only
`refresh` and the interface reload reach the browser as messages. See the
`manage-desktop` skill for end-to-end orientation.

## Updating the running UI

The deployed system interface is the live web UI the user is looking at, so
changes are not applied in place. Its manifest says `critical = true`, which
routes every edit through `update-app`'s careful flow
(`.agents/skills/update-app/references/critical-app.md`): the change is made in
an isolated worktree, **previewed** to the user as a window
(`preview_app.py up --app system_interface --worktree <dir>` boots
`system-interface --preview` from the worktree, over a seeded copy of the live
state directory and a copied registry, and registers it with a labeled
wrapper page as the `system_interface-preview` app; `down` tears it down),
hardened by a background worker at approval, and applied through the general
**update apply** shared with the `update-self` flow:

```bash
python3 .agents/skills/update-self/scripts/update_self.py apply \
    --merge-ref "mngr/update-<slug>" --worker-tree "<work_dir>" \
    --keep-rollback-point --pass-scope "data/.tasks/harden/update-<slug>/pass-scope.json"
```

The apply merges the worker's branch, classifies what changed and does only
what is needed (a dependency refresh, the worker's already-built bundles or a
live build, a pre-flight boot of the merged shell and chat on throwaway
ports), restarts the services agent, then probes: the shell's `/api/health`,
the `/api/health` of every critical app the user can open (at the URL its
registry row names, re-read as the app re-registers), and that
the frontend really serves (the recovery page served while it is not built and an unserved
`/assets` path are both HTTP 200, so the probe reads the `X-Frontend-Built`
header and checks that the module script comes back as JavaScript). Only then
does it ask every open view to reload, through
`system/scripts/refresh_workspace_view.py` (a `reload_system_interface` op on
the loopback-only op route, which reloads the top-level page and every child
frame, plus the Imbue Studio app's own refresh endpoint). On any failure it reverts
the merge as a forward revert commit, restores the pre-apply snapshots it took
before anything destructive ran, and re-confirms health; the exit code reports
the outcome (`0` applied, `2` rolled back, `3` emergency, `1` precondition).
The `update_self_skill` package in `.agents/skills/update-self/python/` and that
skill's `SKILL.md` are the reference.

## The recovery page

The shell serves its recovery page (`recovery_page.py`) in place of the desktop
for two reasons: the interface is not built, or the read of the desktops and
apps the desktop boots from failed. It is a string in the backend rather than
part of the bundle, so it still works when nothing else does.

`static/` is gitignored build output, produced at workspace creation
(`system/scripts/build_workspace.sh`) and by the apply above. Nothing rebuilds
it at service start, so a code refresh that replaces the tree can leave the
backend with nothing to serve. In that state `/` serves the recovery page:
"This workspace's interface needs to be rebuilt".

When the page's startup read (`GET /api/inventory`) gets an error answer from
the shell (its own 500, or a full disk while it seeds the first desktop), the
frontend replaces the page with `/recovery/desktops` (under the base path, with
the page's query, so a pulled-out window's own page comes back as itself). That
page runs the same read itself, so what it shows is the shell's own failure,
not something a URL carries, and it redirects back to the desktop at once when
the read succeeds. It says "This workspace's desktops couldn't be loaded.", or
on a full disk "This workspace is out of space, so its desktops couldn't be
loaded." with "Ask an agent to free up space" in place of "Ask an agent to fix
this", offers Reload (back to the desktop), and keeps the failure's details
first behind "See details". Its agent and its command are told the sentence and
the details as every ask of the desktop's is worded (workspace_ui's
`agentFixTask`, which `shell/agent_asks.py` words again in Python; a `frontend`
test pins the two), and on a full disk to free up space rather than to find a
fault. The page puts `/assist` first itself, since its asks reach a chat with
no shell to write it. A read nothing answered stays on the
desktop's spinner, which tries again on its own. The page offers no "Report a
bug": the embed endpoint that opens Imbue Studio's bug report is part of the
frontend.

The page is the workspace's general recovery surface, so it hands over
an **agent** and a **terminal** rather than a repair. "Ask an agent to fix
this" sends the message the command below carries through the workspace's
primary text action (the main chat on a stock workspace: the failure is the
shell's own, so the ask is about no app), and frames that chat on the page; until
the launch answers it reads "Asking an agent…" and takes no second press, and a
refused attempt is told under it. Until then, behind
"See details" are the command and
"Open this workspace's terminal", whose session of the already-running terminal
app is made in a frame only when that section is first opened. Once an attempt
is refused, the way out is in the open: "Couldn't ask an agent. You can start
one yourself: run this command in the terminal below.", the command with Copy,
and the terminal section opened (or the sentence saying there is no terminal),
and "See details" keeps only why the agent couldn't be asked. The command is a different
route from the button, and the page says so: run in a terminal, it starts a new
chat with an agent straight through mngr instead of asking in the main chat, so
it needs no Chat app and is there for when an agent can't be asked from the
page. With no app to ask an agent
through, the button is not offered and the details and the terminal start
open; with no terminal, the details say so. The page cannot post to another app's origin,
so both launches go through the shell's `POST /api/recovery/launch` (desktop
contracts.md section 5.1), which answers where the launched page is; for the
desktops it reads them again, so the agent is told the failure as it stands. The
command, for an interface that is not built:

```
env -u TMUX mngr create --connect --template chat --label user_created=true --message "/assist Imbue Studio showed the user this failure: This workspace's interface needs to be rebuilt.

Find out why it failed and fix it, then tell the user what was wrong and what you changed."
```

The desktops' line carries their message the same way: in double quotes, with
what a shell would expand inside them (the details are the shell's own text, a
traceback among them) escaped, and a `!` written as `'!'`, which an interactive
shell would otherwise expand from its history.

`--template chat` is what makes the result a chat, and it carries everything
that is not a choice: the shared work directory, the output style, and running
in the workspace tree rather than a worktree of it. It is harness-agnostic --
`output_style` is honored by the claude, codex and pi plugins alike -- so it
neither picks a harness nor can be relied on to.

The rest is where the line departs from what the chat app's
`agent_manager._build_chat_create_command` passes for the same chat, in four
places:

- **`--connect`, against its `--no-connect`.** Someone typing this wants to land
  in the conversation. It is load-bearing rather than decorative: this
  workspace's own `[commands.create] connect = false` is the default it
  overrides.
- **No `--type`, which the builder must pass.** The app is serving a harness the
  user picked from a menu; this page has no such choice to carry, so hardcoding
  one would hand a codex or pi workspace a line that quietly opens claude.
  Omitted, mngr resolves it from `[commands.create] type`.
- **No `--transfer none`, which the builder spells out.** The `chat` template
  already sets it. Unlike the harness this is not the reader's to choose -- an
  agent in a worktree would repair a copy of the workspace instead of the
  workspace -- so a test reads the template and fails if that setting ever
  leaves it.
- **A `--message` carrying the page's own heading** (and the desktops' details),
  so the agent opens already
  knowing what the reader is looking at, worded as the desktop's asks are
  (Imbue Studio telling the agent what the user was shown, never the user
  speaking) behind `/assist`, so the agent runs the workspace's assist flow. The
  button sends the same message. A test ties the message to the heading, since
  a reworded heading would otherwise leave it naming a sentence that appears
  nowhere.

The line also names no agent, so mngr mints one and a second run starts a fresh
conversation rather than colliding with the first. `env -u TMUX` is what lets the
connect half work from the workspace's tmux-backed terminal tabs, which `mngr
connect` otherwise refuses to attach from.

Tests pin the whole of it: the flags against the builder, the line parsed back
into an argv and resolved against the live mngr CLI, the same line word-split by
a real `sh` (because `shlex` expands nothing and a shell does), and the rendered
page's own repair block -- so the suggestion cannot drift into creating something
that is not a chat, into a line that does not run, or into a line other than the
one a reader copies.

An agent and a shell rather than a "rebuild" button because a button has to be
right about what went wrong: the states that strand a workspace here are
dominated by ones where a build dispatched from the server would fail too (no
registry, no memory, a lockfile that does not resolve), and it would fail with
nowhere to report it, on a page with no application to render the failure. It
would also inherit the server's memory band and be protected ahead of the
user's chats and agents. The server builds nothing: the agent and the terminal
session run in apps that are supervised, always running, and at a *lower* (more
protected) memory band than this server, so the page hands the work to
something that outlives it.

App origin labels are minted per workspace, so the page cannot carry them; the
launch route answers the launched app's label and the page's own script derives
the origin from the browser's location, mirroring
`system/libs/workspace_ui/src/origin.ts`. When there is no terminal registered
-- the terminal app starts alongside the other apps, not before them -- the
details say the terminal isn't running yet and the command stands alone.

The page returns to the interface on its own once a bundle exists, so a
rollback (or a build run in that terminal) needs no further action. It polls the
`X-Frontend-Built` header rather than reloading on a timer: a whole-page refresh
would destroy the terminal session every few seconds, right while it is being
typed into. The timer-based reload survives only inside `<noscript>`, where
there is no terminal to protect. The desktops' page polls `GET /api/inventory`
the same way, every ten seconds, and replaces itself with the desktop once a
read answers.

Two things make that state recoverable rather than terminal. Every app-shell
response carries an `X-Frontend-Built` header, so the recovery page is
distinguishable from the real app without pattern-matching its markup -- that is
what the apply's frontend probe reads. And `/assets/<path>` is registered
unconditionally rather than only when the bundle exists at startup: a route
decided at construction time can never notice a bundle that appears later, and
without it asset requests fall through to the SPA catch-all and come back as
`index.html` with a `text/html` type, which the browser refuses as a module
script -- a blank screen instead of the recovery page. A genuinely missing asset
gets a plain 404.

## When the served code is behind the tree

A missing bundle is the loud version of a more general problem: an update lands
by advancing the working tree, and this process only becomes consistent with it
once it restarts into the merged code. The apply does both in one motion, but
an interrupted apply, a failed apply whose rollback could not restore health,
or a hand merge outside the flow can leave a live server rendering old code
over new on-disk state -- silently, which is the shape the geebspace incident
took.

So the server says so. It records the tree HEAD it started from and, when the
live tree has moved *in a way that affects what this process runs*, injects a
`system-interface-update-staleness` meta tag into the built app shell, from
which the frontend renders one dismissible informational line. Three values, checked in
this order:

- `update-emergency` when the apply's emergency record
  (`data/.state/update-apply/emergency.json`) is present -- a rollback that
  could not put a healthy workspace back. It outranks the other two because it
  is the one state here that does not resolve itself, and the one neither of
  them can see: that exit clears the marker, and its rollback has already put
  the tree content back, so both would read as consistent.
- `update-interrupted` when the apply's marker
  (`data/.state/update-apply/marker.json`) is present.
- `updated-not-activated` otherwise.

"Affects what this process runs" is the whole design (see `update_staleness.py`
for the rules and their test table). A bare HEAD comparison would show the
banner near-permanently -- agents commit their ordinary work in this repo
constantly, the apply's own version-history commit lands after the restart, and
a frontend-only apply rebuilds the served bundle without restarting -- so the
check diffs the startup HEAD against the current one and reports only when a
changed path is backend code this process imports, a manifest its environment
was resolved from, or mngr. The banner
informs only; acting on it stays with the agent.

## The update notice

The careful flow's apply (`update_self.py apply --keep-rollback-point`, see
"Updating the running UI") does not discard its snapshots on success: it leaves
`data/.state/update-apply/last-good.json`, a record of the merge it landed, the
copies it kept, and the apps and supervisord programs included in rollback: each critical
app whose program or bundle the apply changed, and every other app and service of
the harden pass it landed (`--pass-scope`), with the programs that pass's scope
names for them. A frontend apply includes
both chat and shell (the critical bundle owners), even if only
one app's source changed, because one build replaces every bundle. The shell turns that
record into a notice only a person closes (`shell/update_notice.py`):
one top banner beside the staleness one, naming every app the record names (or
the workspace, when it names none), saying they were updated a moment ago and
offering "Roll back" and "Everything seems good". It is one banner rather than a
note on each touched app's windows because the record is one rollback point: a
rollback takes everything it names back together. The shell watches the file and
pushes every distinct reading over the socket as `update_notice_changed` (and
seeds it on connect), so the banner appears, shows a rollback's progress and
outcome, and goes away on every window without a reload.

Both verbs are the update-self script's own subcommands, run rather than
reimplemented (`POST /api/updates/pending/confirm` runs `confirm-last`, which
drops the record, and the copies with it when no rollback ran, since a failed
rollback keeps its copies for an agent; `POST /api/updates/pending/rollback` starts
`rollback-last`, which reverts the merge forward, restores the copies, restarts
only the recorded programs, and writes its progress and outcome back into the
record). The rollback is launched detached in its own session: it restarts the
shell's own program when the shell was touched, and supervisord stops that
program as a group, so a child of the shell would die halfway through its own
work. "Roll back" asks first, naming the update and what it restarts; a rollback
whose diff reached the workspace's own setup restores the files and its outcome
names the command an agent must run. A preview shell shows the notice but
refuses both verbs. `GET /api/updates/pending` is how the careful flow learns a
previous update is still unconfirmed.

