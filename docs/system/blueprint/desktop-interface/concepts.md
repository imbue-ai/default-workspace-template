# The desktop interface: concepts and names

Status: agreed (2026-09-19).
Audience: the people and agents who write and implement the V1 spec, [plan-desktop-interface.md](plan-desktop-interface.md), whose exact shapes live in [contracts.md](contracts.md).

This document names every concept of the desktop-style system interface, says what each one is, who owns it, and how it relates to the others.
It supersedes the tabbed-dock vocabulary of the [workspace app model](../workspace-app-model/plan-workspace-app-model.md), and it also retires that model's instance layer: the shell no longer knows what is inside an app.

## 1. What stays

An **app** is a supervised program with a manifest, a registry row, an icon, and its own origin.
A **client** is one person's view of the workspace in one browser context.
The **registry**, the **inventory** of apps and whether they run, the **browser-side contract** between the shell and the pages it frames, and the **embedder relay** to the minds chrome all stay, with the contract revised as section 7 of the plan says.

The principles stay: one owner per fact, the shell is generic and names no app, truth is shared while arrangement is scoped, minimal shell state, no two-phase commits.

One rule of the current frontend survives verbatim: a page's iframe is created once and never re-parented, because re-parenting reloads it.
Windows are positioned boxes that a separate live-page layer mirrors; they are not the iframes' parents.

## 2. The concepts

| Concept                  | Was                              | One line                                                                                                                            | Owner                                                                              | Alternatives considered         |
| ------------------------ | -------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- | ------------------------------- |
| Desktop                  | project, view                    | A named collection of windows with a wallpaper                                                                                      | Shell, shared                                                                      | space, screen, room             |
| Window                   | tab, panel, instance             | One app page: an app, a path under its origin, and a title; exists on exactly one desktop                                           | Desktop, shared                                                                    | pane, frame, card               |
| Placement                | layout entry                     | Where one client keeps one window: frame, state, minimized, and its place in that client's stack                                    | Shell, per client                                                                  | geometry, arrangement           |
| Layout                   | layout                           | One client's ordered placements for one desktop                                                                                     | Shell, per client                                                                  | arrangement                     |
| Backdrop                 | --                               | The area of a desktop behind its windows: the wallpaper and the shortcut grid                                                       | Rendering of a desktop                                                             | surface, canvas, stage          |
| Wallpaper                | --                               | The image a desktop's backdrop shows                                                                                                | Desktop, shared                                                                    | background                      |
| Shortcut                 | shortcut (rail row)              | An entry on the backdrop that runs an app action, in one grid cell                                                                  | A person's list, shared                                                            | icon (its rendering), pin, tile |
| Launch path              | action, instance create          | A path under an app's origin that an app declares as a way to start something, with a label and optional parameters                 | Manifest                                                                           | action, entry point             |
| Title bar                | tab header                       | A window's top strip: icon, title, window menu, and the window controls                                                             | Window                                                                             | header, chrome                  |
| Taskbar                  | -- (the old "dock" was dockview) | The bar along the bottom: the launcher field, one entry per window, the system tray                                                 | Rendered, not stored                                                               | dock, panel, shelf              |
| Launcher                 | New Tab page, start menu         | The text field at the taskbar's left and the menu it opens                                                                          | Client, transient                                                                  | start menu, spotlight           |
| System tray              | --                               | The taskbar's right end, a row of tray widgets                                                                                      | Taskbar                                                                            | status area                     |
| Tray widget              | --                               | One self-contained thing in the tray; V1 ships Desktops                                                                             | Taskbar                                                                            | applet, indicator               |
| Theme                    | design system tokens             | A whole look: a folder of style files, assets, and a manifest, written to the tokens, parts, and chrome slots of the theme contract | A folder under `system/themes/` or `themes/`; the choices in `desktop_themes.json` | skin                            |
| Phone layout, touch mode | device kind `mobile`             | Two render policies, from the viewport's size and from pointer type                                                                 | Derived at render time                                                             | mobile mode                     |

The sections below define each one.

### 2.1 Desktop

A desktop has an id (the slugified name, stable across renames), a name, a **wallpaper**, a **theme** (its own choice, or none to wear the workspace's default), its **windows**, and an **owner** by convention (its record also keeps a colour and a glyph, which nothing draws any more).
It holds no shortcuts: its backdrop draws its owner's (section 2.5).
Everything on a desktop is shared truth: every client sees the same desktops with the same windows and wallpaper, and on each backdrop the same shortcuts.
A workspace always has at least one desktop; deleting the last one is refused, and a fresh workspace starts with one default desktop.
There is no unfiltered "Everything" desktop; the launcher is how you reach everything on the machine.

Every desktop is shared. A private mode was considered and dropped: a window holds a resource for everyone, so nothing about a desktop is actually partitioned, and the concept bought nothing. A visiting user is kept off the owner's desktop by being given one of their own on arrival (the plan's section 3.10), written with their key as its owner (the multiplayer spec, section 8.1); the owner's desktops carry no key. Ownership is what the overview and the person cards list desktops by, and viewing someone else's desktop is switching the client there with the viewing chrome on (section 8.3); it is a convention, not a lock.

### 2.2 Window

A window is one app page: the app, the path the page is at under the app's origin, and the title the page last reported.
It belongs to exactly one desktop, and it is shared: opening a window puts it on the desktop for every client, and closing it removes it for every client.
A window has an id, minted when it is opened and never reused, which is how placements refer to it and how a page learns which window frames it.

The path and the title are live shared state.
Whoever drives the page changes them, the page reports them, and every other client's page follows, which is what makes a shared desktop a primitive kind of app sharing.
An app that keeps its state in its URL gets that for free; the convention for app authors is that anything another person should see belongs in the URL.
That is a *linked* window, the default.
A window an app's manifest pins may instead be *independent*: its home path is shared, but the path and title each client's page is at are that client's own, stored per client and followed by no one (pinned-taskbar-entries plan section 3.2).

The shell stores nothing else about what a window shows.
It has no status, no listing of what is inside an app, and no verbs on the app's things; a window's menu offers only what the shell itself can do.

### 2.3 Placement and layout

A placement is how one client keeps one window: the **frame** (a rectangle in fractions of the backdrop), the **state** (`NORMAL`, `SNAPPED_LEFT`, `SNAPPED_RIGHT`, `MAXIMIZED`, or `FULLSCREEN`, the last filling the whole viewport over the taskbar with no title bar; the Screen spec's L2 layer), whether it is **minimized**, and whether it is **detached** (pulled out into a desktop window of the embedding chrome's own, the desktop drawing nothing in its place and keeping its frame for a return; contracts section 4.2 and mngr's `specs/pull-out-window/spec.md`).
The frame is kept through every state, so restore always has somewhere to go, and minimized and detached are orthogonal to the state.
A layout is one client's placements for one desktop, in stacking order, last on top.
Raising, minimizing, maximizing, snapping, moving, and resizing are per client and never leave the client.

A window that a client has no placement for is minimized with a default frame: the pinned frame for a pinned window, where its app says its windows first open (section 2.7) for one whose app says so, else a cascaded frame.
That one rule makes a window opened from another client, or by an agent, appear in this client's taskbar without moving anything under its pointer, and it is why no seed files are needed.

### 2.4 Backdrop and wallpaper

The backdrop is the desktop as drawn behind its windows: the wallpaper filling the area above the taskbar, with the shortcut grid over it.
It never scrolls.
A wallpaper is a reference to a bundled image or a file under the shell's data directory, stored on the desktop.
A desktop with no wallpaper shows the theme's default.

### 2.5 Shortcut and the grid

A shortcut runs an app's launch path, in `focus` or `new` mode as today, and sits in one cell of the backdrop's grid.
A shortcut belongs to a person, not to a desktop: each person has one list, and a backdrop draws the list of its desktop's owner, so a person's shortcuts are the same on every desktop they own (`docs/system/blueprint/per-person-desktop-icons/plan-per-person-desktop-icons.md`).
A desktop whose owner has no list on file shows the workspace owner's, and follows the owner's changes.
A person changes only their own list: someone viewing another person's desktop sees that person's shortcuts, following their changes live, and can add, move, remove, or run none.
A person's first change to their shortcuts gives them a list of their own, starting from the workspace owner's as it stands then, and the two are independent from then on; so a visiting user sees the owner's shortcuts until they change one.
A shortcut's cell is stored with it, so a person's desktops look the same from every client of the same shape.
The grid itself is derived from the backdrop size and the theme's cell metrics, never stored.
A stored cell outside the current grid, or colliding with another, is placed at the nearest free cell at render time without being rewritten, so a phone showing a wide desktop degrades gracefully and the wide arrangement comes back on the wide screen.
Removing every shortcut changes nothing about the apps.
A shortcut's target is a tagged union with one V1 variant, a launch path, so a window target can be added later without a migration.

### 2.6 Launch path

An app declares in its manifest the paths that start something, with optional parameters: a GET launch path is a page the shell opens with the parameters as its query (`File Viewer` at `/home/user/workspace/` with `path`); a POST launch path is one the shell posts the parameters to, and the app answers the page to open (`Terminal` at `/new`, `New Chat` at `/api/chats/intake`), so a page that creates something is never a page a reload could run again (the post-launch-paths plan).
A shortcut, a launcher tile, an agent's open, and a page's own request all run a launch path: a window opens at a GET launch path's page, or at the page a POST launch path answers.
An app that declares none has one, `Open <display name>` at `/`.
A launch path may name one of its parameters as its `text_param` or its `draft_param`: the launcher then offers it as a free-text row that sends (or drafts) whatever was typed into the field (launcher-and-getting-started plan section 3.1; the post-launch-paths plan section 3.1).
A page that ends up somewhere else reports its real path, and the window follows.

### 2.7 Title bar and window controls

Left to right: while the window is focused, the window menu (three dots), Refresh, "Chat about this app" (a speech balloon, on every window of an app that is not internal; the multiplayer spec, section 9), and Share; the app icon and the title centred over the bar; then at the right edge minimize, maximize (fullscreen and restore when maximized), close.
No status indicator.
Share asks the Imbue Studio chrome to open its share settings for the window's app (`minds:open-share-settings` with the app's name).
It is offered to the workspace's owner, under a chrome that has said what it can do, on every window of an app that is not internal, the chat and the terminal included.
It never sits over the centred title, whose width the bar estimates from its length: it is a glyph and the word "Share" where the title leaves room for both, the glyph alone where it leaves room for that, and not drawn where it leaves room for neither, which leaves Share to the window menu.
A theme that sets the title in the bar's own run always gets the word.
The Classic Mac and Windows 2000 themes, whose title bar controls have no room for a word, hide it and leave Share to the window menu.
"Chat about this app" opens the chat about the app (the one labelled `app_chat` with the app's name, else the one titled "<App display name> Chat", made with both on the default provider when there is none; the chat app's own windows open "Chat Chat") through the chat app's `app-chat` launch path, and lays the two windows out side by side for this client, the chat on the half it was already nearer and on top (section 9.2 of the spec).
The title bar is the drag handle; double-click toggles maximize; dragging to the left or right edge snaps to that half, and to the top edge maximizes.
An app's manifest may declare **window settings** (its `[window]` table; contracts section 2), each on its own; the onboarding checklist, a small panel that sits beside the work rather than a window to work in, declares all four. A **compact title bar** (`title_bar = "compact"`) draws the app icon and the title at the left, then the window controls: no window menu, Refresh, or title actions, and, under the standard theme, no rule under the bar and the bar's colour carried on into the page; the window may be smaller than a standard one. A window that **cannot maximize** (`can_maximize = false`) has no maximize control under either bar: a double click on its bar does nothing, a drag to an edge does not snap it, no menu offers to maximize it or make it fullscreen, and an agent's layout op that would is refused. A window that **fits its content's height** (`fits_content_height = true`) takes the height its page says its content needs, its bottom edge kept where it is; a person may still make it taller or shorter, by dragging an edge or picking a size under Move and resize, and it keeps that height until the page's content changes. An app may also say **where and at what size its windows first open** (`opens_at = "bottom_left"`, `open_width`, `open_height`, in pixels), in place of the cascade, for a client that has not placed one yet. Whichever it declares, the window still moves and resizes, and keeps its title bar, which no setting removes.
A fullscreen window has no title bar: a strip at its top edge shows on hover with Exit fullscreen and, where the Imbue Studio chrome can take the whole app window with the keyboard locked, Immersive (the Screen spec, section 12; mngr's `specs/screen-studio-integration/spec.md`).
A client that cannot hover (a touch client, or a device that reports no hover) cannot bring that strip up, so its fullscreen window also carries the words "Exit fullscreen" at its top right, a small, dimmed control with a finger's target around it, which stays shown; a client with a mouse has the strip alone, and a fullscreen window on somebody else's desktop, which is only looked at, has no such control. Where a touch client can hover the strip up as well, that control stands in the place of the strip's own Exit fullscreen.
The window menu offers Move and resize, Fullscreen, Immersive (where the chrome can), Open in its own window (where the embedding chrome can pull windows out), Share (for every app that is not internal), Quit the app (which closes every window of it and stops it; `docs/system/specs/stop-when-no-windows.md`), and Close.
Close removes the window from the desktop for everyone; there is no separate "remove from desktop".
A pinned window keeps its close control and its menus' Close, and each closes it for this client alone: the shared window is never closed, only minimized, and its entry leaves this client's bar until something shows the window again.

### 2.8 Taskbar, launcher, system tray, tray widgets

The taskbar is the bar along the bottom of the viewport.
Left to right: the **launcher field**; one **taskbar entry** per window of the active desktop, in the order the windows were opened, minimized and pulled-out ones marked; then the **system tray**.
An entry shows the app icon and the title.
A pinned window's entry is a plain bar entry like any other window's (absent while this client has closed the window), and a client may draw the app's creature (the workspace's avatar) floating above the windows beside it (pinned-taskbar-entries plan section 4.2).
Clicking an entry restores a minimized window and raises it, shows a pulled-out window's own desktop window, minimized or not, minimizes the top window, or raises any other window.

The launcher is the text field and the menu it opens above the field: one row per launch path of every app, window rows (every desktop's windows, while typing), and at the foot the free-text rows, which send the typed text to whichever app declares a launch path with a `text_param` (the chat's new chat, and its send to an existing chat).
One row is always highlighted; Enter runs it, Ctrl+Enter (Cmd+Enter on macOS) runs the secondary free-text row, and typing filters the rows.
It is a menu, one per client, closed by a choice, a click outside, or Escape, and it is not a window.
Opening something from it opens a window on the active desktop; the "Start something" intents and the template shelves the New Tab page showed are the Getting Started app's (launcher-and-getting-started plan section 3.6).

The system tray holds the tray widgets, each a self-contained component with one popover.
V1 shipped two: **Presence** (one profile picture per connected user, the viewer's own last and ringed, drawn only while two or more are connected; the share identity spec) and **Desktops** (one glyph per desktop, the active one marked; click switches; the menu offers new desktop, settings, delete). A Running apps widget (one icon per running app, listing its windows and launch paths) shipped first and was removed as duplicating the taskbar entries and the launcher. The multiplayer spec then made the tray the people and the agent (its section 6) and replaced the Desktops widget with the **overview button** between the launcher field and the window entries (its section 8.2): the overview it opens creates, switches, renames, reorders, and deletes desktops, and the wallpaper is set from the backdrop's context menu.

### 2.9 The word "dock"

Today "dock" means the dockview surface, and "to dock a tab" means to place it there, in the shell's code, tests, README, and the `manage-layout` and `manage-projects` skills.
The bottom bar is the taskbar.
Neither sense of "dock" survives V1; the change purges the word from every file it touches.

### 2.10 Theme

A theme is a folder: style files, assets, and a `theme.toml`, under `system/themes/` (built in) or `themes/` (made in the workspace).
It styles the interface only through the theme contract: the tokens (the `--c-*` colour tokens and type roles of `system/libs/workspace_ui/src/base.css`, plus the desktop's own, such as title bar height and window radius), the named parts, and the title bar's chrome slots.
The standard look is a theme too, and the base every other theme starts from; Classic Mac and Windows 2000 ship beside it.
The workspace has a default theme, and a desktop may wear its own; a desktop's windows, and the pages in them of every app that takes part in themes, wear that desktop's theme.
Every component styles itself from tokens, semantic utilities, and parts only.
The metrics behaviour needs are read from the computed tokens by one function whenever the theme changes, so no number lives in two places.
The spec is `docs/system/blueprint/workspace-themes/plan-workspace-themes.md`.

### 2.11 The phone layout and touch mode

Two independent render policies, each from a live media query, neither stored.
The phone layout (a phone-sized viewport, either way round): a bar, a home grid, and one window at a time instead of the desktop, over the same windows and desktops (`plan-phone-interface.md`).
Touch mode (coarse pointer): larger hit targets, long-press instead of right-click, no hover-revealed controls, no resize handles.
A phone is both; a desktop window as small as a phone is phone only; a touch laptop or a tablet is touch only.
Nothing branches on a stored device kind, and the client record no longer carries one.

## 3. How they relate

```mermaid
flowchart TB
    subgraph shared["Shared truth (server, every client)"]
        App["App (registry row, manifest, launch paths)"]
        Desktop["Desktop: name, owner, wallpaper"]
        Window["Window: id, app, path, title"]
        Shortcut["Shortcut: app, launch path, mode, cell; one list per person"]
    end
    subgraph scoped["Scoped truth (server, one client)"]
        Client["Client: id, active desktop"]
        Layout["Layout of one desktop"]
        Placement["Placement: frame, state, minimized"]
    end
    subgraph rendered["Rendered (browser, not stored)"]
        Backdrop["Backdrop: wallpaper + shortcut grid"]
        Taskbar["Taskbar: launcher field, overview button, entries, tray"]
        Tray["Tray: the people and the agent"]
        Page["Live page (one iframe per window)"]
    end
    Desktop -->|holds| Window
    Desktop -->|shows its owner's| Shortcut
    Window -->|a page of| App
    Shortcut -->|runs a launch path of| App
    Client -->|one per desktop| Layout
    Layout -->|ordered| Placement
    Placement -->|places| Window
    Desktop -->|drawn as| Backdrop
    Layout -->|entries from| Taskbar
    Taskbar --> Tray
    Window -->|mirrored by| Page
```

| Fact or verb                                                                                         | Owner                                                        |
| ---------------------------------------------------------------------------------------------------- | ------------------------------------------------------------ |
| Which apps exist, their display name, icon, launch paths; whether an app runs; Stop, Start, and Quit | Manifest and registry; the shell via supervisord (unchanged) |
| What is inside an app: its chats, sessions, folders, their names and status                          | The app, in its own pages (new)                              |
| Desktops: name, owner, wallpaper, windows, and their order                                           | Shell, shared                                                |
| Shortcuts and their cells, one list per person                                                       | Shell, shared                                                |
| Open and close a window; a window's path and title                                                   | Shell, shared; the page reports path and title               |
| Frame, state, minimized, stacking order; the active desktop                                          | Shell, per client                                            |
| Which taskbar entries show, which tray widgets exist                                                 | Derived in the browser from the layout and the inventory     |

## 4. Verbs

Per window: open, raise, minimize, restore, maximize, snap left, snap right, move, resize, navigate, refresh, share, close.
Per desktop: create, rename, reorder, set the wallpaper, delete, switch to, view (someone else's).
Per person: add, move, and remove shortcuts.
Per app: stop, start.
The agent-facing `workspace-layout` speaks the same verbs, targets exactly one client for the per-client ones, and applies every op to the stored files so no browser needs to be connected.

## 5. What goes away

- dockview, its serialized document, the Python editor over it, tab groups, tiled splits, and the vendor CSS overrides.
- The shell's instance layer: the instances API and the relay verbs, the inventory's instance lists and nudges, provisional and sub-agent instances, referenced-lifetime deletion, the tab rebind route, the `{tab}` placeholder, and the `app:<name>?instance=<key>` address grammar.
- The left rail and its responsibilities, redistributed: view identity and switching to the Desktops widget (itself since replaced by the overview, section 2.8); shortcut rows to the backdrop; the All-apps popover and search to the launcher; the tab list to the taskbar entries and the launcher's "On this desktop" section; the row menu to the window menu.
- The New Tab page as a panel: the "dock is never empty" rule and launcher retirement. An empty desktop is a backdrop with shortcuts.
- The Everything view, the per-device seed files, and the stored device kind.
- The boot-time layout migration; V1 is a hard cutover that ignores the old state files.

## 6. What each prototype contributes

From Kanjun's `desktop-mode`: the snap zones with an edge threshold and the fractional re-hang on un-snap, the "scale from the user's own placement, never from the last clamped result" resize policy (here as fractional frames), the inert-background-page rule for click-to-raise (kept for touch clients only, plan section 4.2), the taskbar entry click policy, and the Playwright coverage of window gestures.
Not taken: dockview floating groups, window state fanned across panel params, the pet subsystem, the chat app's draft flow, the hard-coded wallpaper.

From Gleb's `desktop-shell`: the shape of a desktop document with pure editors on both sides of the wire, the icon grid with nearest-free-cell collision and drawn-position-versus-saved-cell, the resize edges, the chat list beside an inner chat frame with pages held alive across picks, and the taskbar built from live state rather than from stored entries.
Not taken: the god modules (the same logic is re-cut into components over one store), close-means-stop, agent close meaning minimize, pixel geometry, the shell rendering an app's list, and mngr labels reaching the shell.

## 7. Decisions

Recorded here so the spec need not re-argue them.

1. dockview is dropped; the window manager is pure geometry and state reducers plus thin Mithril views on pointer events, with no new npm dependency, and the gesture layer sits behind one small interface so interact.js could replace it later.
2. The Everything view is dropped; a workspace always has one desktop.
3. Windows are shared per desktop; placements, including stacking order, are per client; a window without a placement is minimized.
4. Shortcuts are a person's, not a desktop's: one list, drawn on every desktop the person owns and shown read-only to anyone viewing one (section 2.5). Their cells are shared and fitted to the current grid at render time.
5. Geometry is fractions of the backdrop.
6. Taskbar entries are the active desktop's windows in this client; a pinned window's entry is a plain bar entry, and the app's creature may float above the windows beside it.
7. The launcher is a text field and the menu it opens, never a window.
8. The shell has no instance layer; apps own their things, and the chat app lists its chats inside its own page with an inner frame per selected chat, keeping its single-chat page for direct launches.
9. A window's close removes it for everyone; minimize is the per-client way to get it out of sight. Whether the app keeps what the window showed is the app's rule (decision 16).
10. The phone layout and touch are render policies from media queries, and mobile is in scope for V1.
11. The `{tab}` placeholder, tab ids on the wire, and the rebind route go.
12. Agent verbs are window and desktop verbs only; `split` and `move` become `place`.
13. Every desktop is shared; there is no sharing mode. A visiting user gets a desktop of their own on arrival instead.
14. A window's URL is followed live by every client, navigated in-app where the page can and by reload otherwise, never echoed back to the client that drove it. The independent scope is the one exception: such a window's path is each client's own, and only an agent's `navigate` moves one client's page.
15. A seeded shortcut opens a new window of its app, labelled with the app's name; the app decides what a new window holds (the chat's is its list, never a new chat). The browser's, Getting Started's, and the chat's are focus-mode shortcuts, each an app one window is enough of (the chat's raises its pinned list) (`docs/system/specs/window-bound-resources.md`, launcher-and-getting-started plan section 3.6).
16. A terminal is window-bound: the app collects the resource once a window has shown it and none does any more, told of closes by the shell and sweeping the shell's windows regardless; the shell destroys nothing. The browser was window-bound too until the Screen spec (`docs/system/specs/screen/spec.md`, D3 and D15): it runs on the Screen now, whose stack never stops for emptiness, so no window close collects it.
17. The fleet holds one browser; closing its last window stops it and keeps its profile, and its next window starts it again. Superseded by the Screen spec (`docs/system/specs/screen/spec.md`, D3 and D15): the browser is a launch path of the Screen, whose stack never stops for emptiness, so closing the last Screen window stops nothing.
18. An agent that wants a terminal, or the Screen (the browser runs on it), opens a window for it, minimized, and with nobody connected the window is still opened, unplaced.
