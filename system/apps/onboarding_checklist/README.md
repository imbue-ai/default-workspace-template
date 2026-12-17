# onboarding_checklist (the app)

The Onboarding checklist: one small page listing the five things worth trying
in a new workspace, in order, as a plain compact list: a done item has a filled
check and its words crossed off, and an item the page has shown not done pops
its check in when the page next shows it done (not under reduced motion). There
is no heading and no progress bar. A click on an entry shows where that thing
is (its pointer), or for building an app or connecting data asks the agent
for help, or starts the tour, whether or not it is done. It is an app like
any other: a desktop is seeded with its shortcut and the launcher lists it,
both right after the chat's (`launcher_rank = 12` in `app.toml`), and its
window can be closed and opened again. Its `[window]` table gives its window
the compact title bar, keeps it from being maximized, lets the page set its
height, and has the window first show in the desktop's bottom-left corner, 260
pixels wide and 220 high until the page says how tall its list is, however it
is opened, for a browser that has not placed it yet (`title_bar = "compact"`,
`can_maximize = false`, `fits_content_height = true`, `opens_at = "bottom_left"`,
`open_width = 260`, `open_height = 220`).

The desktop opens it by itself once the workspace's agent has worked for 15
seconds without a break, once per workspace, and again as the tour ends, by
sending the message `onboarding:show-checklist`, which the manifest registers
(`[[message_handlers]]`), so the shell never names the app. One already open
is raised where the person has placed it and reloaded (`reload_when_raised`),
so the tour's item shows done as the tour ends. The page that loads then pops
that item's check in: the page keeps the items it has shown not done for the
tab's session (`sessionStorage`, `frontend/src/models/checkPops.ts`) until
their pop has played to its end. Once the items are read, the page keeps the
shell told how tall its list is (the contract's `reportContentHeight`,
`shell:content-height`), and the shell draws the window that tall, its bottom
edge kept.

The items, their order, their words and the rule for done come from the
`onboarding_activity` library (`system/libs/onboarding_activity`), which the
chat's new-chat suggestions read too. The app stores nothing. A click on an
entry is told to the shell (`shell:onboarding-activity`, with the entry's id
and whether it was done), which keeps it in its client-activity log as a
`checklist_item_clicked` (desktop contracts.md section 6).

| Entry | Its words | A click | How the page asks for it |
|---|---|---|---|
| `tour` | Take a quick tour | the shell's show-around tour starts from its first card, run again when it is done | `shell:start-tour` |
| `build_app` | Build an app | "Can you help me build an app?" is sent to the main chat, which the chat window shows, and the agent answers with the scripted reply the chat app asks it for | `shell:start-with-text {text}`, as for `connect_data` |
| `connect_data` | Connect your data | "Can you help me connect my data?" is sent to the main chat, which the chat window shows | `shell:start-with-text {text}`: the shell runs its launcher's first free-text row with it, the chat app's "Send to main chat" |
| `phone_access` | Access Studio on mobile | the chrome's share panel opens with a bubble at its phone control | `minds:open-share-settings {coachMark: "mobile-access"}` |
| `new_chat` | Work in parallel | the chat list's New chat button pulses, with a bubble at it | `shell:message` carrying `onboarding:show-new-chat-pointer`, which the chat app registers |

`phone_access` needs a chrome that draws coach marks: where the shell's
handshake does not say one does, that entry is listed but cannot be clicked.
The words of both requests are the shared library's
(`system/libs/workspace_ui/src/onboarding_pointers.ts`), which the chat app
uses too; the chat app's README says how it asks for the reply to the
request for help building an app.

The page is a build of `frontend/`, one of the npm workspace's frontends
(`system/package.json`), into `src/onboarding_checklist/static/`. It reads the
items when it loads, when the shell says its window is shown, when the window
gets focus, and every 10 seconds while it is on screen; it reads nothing while
hidden. The Flask server in `src/onboarding_checklist/server.py` serves, on
port 8070:

- `GET /`: the page (a placeholder until the frontend is built), with its
  bundle under `/assets/`.
- `GET /api/items`: `{"items": [{"id", "label", "is_done"}, ...]}`, the five
  items in order. An item whose state cannot be read (an unreadable marker, an
  unreadable registry) is answered `is_done: false` and logged at warning. The
  route is not limited to the workspace's owner.
- `GET /api/health`: `{"status", "is_frontend_built"}`, which the page served
  while the frontend is not built (every app's not-built page,
  `app_manifest.failure_pages`) checks to come back on its own.
- `GET /api/schema`: the OpenAPI document of these routes
  (the app SDK, `imbue.app_sdk`); the manifest's `api_schema_path`.
- `GET /_static/app_contract.js`: the shell's browser-side contract module,
  served from this origin as every app serves it.
- `GET /_static/themes/<path>`: the workspace's theme bundles, served from this
  origin as every themed app serves them.

It runs as the `onboarding-checklist` supervisord program
(`system/supervisord.conf.d/onboarding-checklist.conf`) from the workspace venv
(`.venv/bin/onboarding-checklist`). The program line registers `app.toml` and
the port through `forward_port.py` before the server starts, at boot, so the
launcher lists the app and the desktop can open it on a workspace nobody has
opened it in. The shell stops the program a minute after its last window
closes and starts it again on the next request (`stop_when_no_windows`), or
before the shell shows the checklist by itself, so that window never opens on
the loading page of a stopped app. The
entry point never registers, so a preview (`[preview]` in `app.toml`) boots it
on a free port beside the live one with `ONBOARDING_CHECKLIST_PORT` and
`ONBOARDING_CHECKLIST_HOST`.

```bash
# Backend, from the repo root
.venv/bin/onboarding-checklist

# Frontend
cd system/apps/onboarding_checklist/frontend && npm run dev

# Tests
cd system/apps/onboarding_checklist && uv run --no-sync pytest
cd system/apps/onboarding_checklist/frontend && npx vitest run
```
