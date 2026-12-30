# workspace_ui

The workspace frontends' shared JavaScript library: what the shell
(`system/apps/system_interface/frontend`), the chat page
(`system/apps/chat/frontend`), the Getting Started page
(`system/apps/getting_started/frontend`), the Onboarding checklist
(`system/apps/onboarding_checklist/frontend`), Files
(`system/apps/files/frontend`), and Routines
(`system/apps/routines/frontend`) have in common. Source only: there is
no build here, each app's vite build compiles the modules it imports
(`@imbue/workspace-ui/src/<module>`), and the packages are one npm
workspace rooted at `system/package.json` (one `npm ci`, one lockfile).

- `src/tokens.css`: the design system's tokens (colour, type, size, radius,
  shadow, motion). `src/base.css` exposes them as Tailwind utilities and holds
  the typography roles, the base layer and the component keyframes. Each app's
  stylesheet imports `base.css` after `@import "tailwindcss"` and adds its own
  rules. `docs/system/design-system.md` says what the system is, and
  `system/apps/system_interface/frontend/style_guide.md` how the CSS is written.
- `src/components/`: the shared Mithril recipes (Button, Checkbox, Switch,
  Modal, NoticeDialog, the Menu, the Dropdown that picks a value, the
  SegmentedControl, fields, cards and tiles, badges, banners and toasts, the
  breadcrumb, avatars, status dots, the meter, the disclosure, the resize
  handle, popover cards, tooltips, icons, the page patterns, the modal
  backdrop, and the coach mark, a bubble with an arrow and a "Got it" button
  that points at one control of the page that draws it;
  `docs/system/design-system.md` lists each with its options); beside it at `src/`, `DestroyConfirmDialog.ts`, `portal.ts`, and
  `menu-position.ts` (the pure geometry the Menu and the Dropdown place
  themselves with).
- `src/base-path.ts`, `src/origin.ts`, and
  `src/models/` (`ClientIdentity`, `http`, `backoff`, `ws-json`,
  `request-error`, `failure`, and `toasts`, the queue `components/toasts.ts` draws): the base helpers every page
  shares.
- How a failed request is told (`models/failure.ts`, `models/http.ts`,
  `models/request-error.ts`): one reader, `readFailure`, says what went wrong,
  for the REST helpers (`HttpError.failure`) and for a mithril rejection
  (`describeRequestFailure`) alike: a route's `user_facing_message` (a sentence
  for people, which owes the person help unless the body says `routine: true`:
  ordinary operation the sentence fully explains, so nothing is broken), else its
  `detail` or `error` (a reason, developer text), else no answer (nothing
  answered, or a gateway status 502, 503 or 504 with no JSON reason), else
  nothing. `failureSentence(failure, whatFailed)` is the one place that becomes
  words, `whatFailed` being a sentence stem ("This window couldn't be closed"):
  the server's sentence as written; no answer as "The workspace didn't answer.
  Try again in a moment." for a read and "The workspace didn't answer. This
  may not have gone through." for a change, never
  prefixed with what failed (and never "nothing was changed": Imbue Studio's
  forward proxy can send a gateway status after the request arrived); a refusal
  (4xx) with a reason as "<what failed>."; anything else as the fallback "<what
  failed>. Try again.". Its `retry` option says how the person can retry it:
  `"redo"` (the default: by doing it again, such as pressing the control they
  just pressed) keeps "Try again." and "Try again in a moment."; `"button"` (a
  Try again button beside the sentence, or the open dialog's own button) and
  `"none"` (nothing can retry it) leave them out. A screen not yet worded
  this way shows `failureText` (an `HttpError`'s `message`, and
  `describeRequestError`): the server's own reason, else our sentence. The status and the
  server's own text go behind "See details" (`src/components/SeeDetails.ts`,
  which `NoticeDialog` draws from its `details`).
- Where a failure is told: a failed action (a click, save, submit, rename,
  delete, drag or start) raises a toast; a failed render (a page, pane, list
  or section that could not load) shows `FailureState` in its place; a value
  out of range or a name already taken stays under its field
  (`FIELD_ERROR_CLASS`). Apps do not build error components of their own.
- A failure's remedies, through the shell that frames the page
  (`src/components/FailureButtons.ts`). `FailureRemedies` is what a failure
  that owes help (`isHelpOwed`) offers, so a surface draws it rather than
  choosing buttons: `AskAgentToFixButton` while a shell frames the page, or
  `ReportBugButton` in its place where the surface passes `isAgentWithheld`
  because the ask would go through what failed (such as the chat app's own
  server not answering); nothing without a shell (no handshake says
  `canReportBug`), and nothing for a failure that owes none. `request` and `askLabel` name a task other than finding and
  fixing the fault ("Ask an agent to rebuild it").
  `AskAgentToFixButton` calls `askAgentToFix(connection, request, delivery?)`
  (`src/app_contract.ts`), which sends one task text for every caller,
  written as Imbue Studio about the user (what the person was shown, the
  details verbatim, what to do), as `shell:ask-agent`; the shell puts
  `/assist` and the app and window the ask came from ahead of it
  (`assistRequest`) and sends it to the chat about the page's app, beside the
  page's window (`delivery`: `main-chat` sends it to the main chat whatever
  the app, `draft` leaves it unsent in a chat's message box). The button reads
  "Asking an agent…", disabled, until the shell answers
  (`shell:ask-agent-result`; a request settles as not answered at once
  without a shell, on a handshake from a shell that started again, and on
  `disconnect()`). The shell toasts a refused ask, never the page: one that
  owes help offers "Draft it in a chat" and "Report a bug", whose report
  carries what the agent was asked. `startWithText` is answered the same way.
  `ReportBugButton` (the `bug` icon before its words, as every "Report a bug"
  draws) sends `shell:report-bug {message, details}` and renders only where
  the shell's handshake said `canReportBug` (the embedder's `opensHelp`, and
  only for a built-in app's page). Each reads the connection as it renders,
  so the page redraws on a handshake. The shell opens the report itself
  (`src/report-bug.ts`), capped at the embed contract's
  `MAX_HELP_ERROR_DETAILS_LENGTH`.
- `FailureState` is the in-page failure state: one sentence, its "See
  details", the surface's own way out (`action`: "Try again", "Start",
  "Reload") and `FailureRemedies`. Page-sized it is `emptyState`'s sibling,
  centred in the space it fills; `inline: true` is the same inside a section,
  a sidebar, a column or a dialog body, left-aligned at caption size; in a
  container under 280px wide its buttons stack full width and their words
  wrap. `fillsWindow: true` is for a page whose only content is the state:
  it is as tall as the window and centred in it.
  `moreActions` adds further ways out of the surface's own ("Switch
  provider"), drawn after `action` in the same row. Its first button is
  primary and the rest secondary, none bare: the surface's own way out leads
  where there is one, else its remedy does
  (`failureButtonVariant` in `src/app_contract.ts`, which toasts and the page
  kit's failure state follow too). `onInverse: true` draws it on the inverse
  surface (a dark cover): the sentence in `content-inverse`, See details in
  the inverse colours, and the buttons in the dark surface's pair,
  `primary-inverse` and `secondary-inverse` (`mountFailureState` takes the
  same options):

  ```ts
  m(FailureState, {
    connection,
    failure: { message: "The runs couldn't load.", details, isHelpOwed: true },
    action: { label: "Try again", onclick: reload },
    extra: "runs-failed py-10",
  });
  ```
- Toasts (`src/models/toasts.ts`, drawn by `src/components/toasts.ts`):
  the caller of `ToastQueue.show` says which kind it shows. A plain note goes
  after five seconds; a lasting one (`isLasting: true`) stays until
  dismissed, with a close control, its details behind "See details" and its
  buttons ("Try again", ...), the first `primary-inverse` and the rest
  `secondary-inverse`, at most three on screen. Every toast has a hairline
  edge, so it stands off a dark surface under it. A toast that says the
  same as one already up (message and details) replaces it. A lasting toast
  says whether its failure owes the person help (`isHelpOwed`), and
  `Toasts` draws "Ask an agent to fix this" on it while the page passes
  `onAskAgent` (`askAgentFromToasts(connection)` for a framed page, whose
  refused ask the shell toasts; read "Asking an agent…" until it settles;
  the handler is given the toast's `agentRequest`, which is its message and
  details unless the caller named more, such as an instruction)
  unless the toast says `isAgentWithheld`, and "Report a bug" in its place
  while the page passes only `onReportBug` (unless the caller passed
  `isBugReportWithheld`, for a failure a user's own app caused), each decided
  at each draw, so a toast shown before
  the page learned it can ask an agent or open a bug report gains the button
  once it does. Pressing a button dismisses
  its toast, except one marked `keepsToast` (a button that hands the failure
  on, "Ask an agent to ...", and "Report a bug"), after which the toast's
  other buttons still apply. Such a button's `run` may answer a promise of
  how the hand-off went (`HandOffOutcome`), and its toast goes once it is
  `"delivered"` (the toast's own "Ask an agent to fix this" answers so once
  the ask's chat opened); `"not-delivered"` leaves it up, the refusal being
  told on its own. An action with `pending` (`{isPending, label}`)
  is drawn disabled under `label` while `isPending()` holds, read at each
  draw, and an action's `icon` is drawn before its words. A plain toast may carry
  details too: it then takes presses, shows "See details" and a close
  button, and stays once its details are opened (`ToastQueue.hold`, which
  `Toasts` calls through `onHold`).
- `src/app_contract.ts`: an app page's side of the browser-side contract
  (contracts.md section 10 of the workspace app model, extended by section 7
  of the desktop interface's contracts.md), which the shell's frontend also
  builds into the module every app serves at `/_static/app_contract.js` from
  its own origin, and which follows the link clicks and script popups of a
  page a shell frames (its handshake has arrived) by one rule
  (desktop-interface contracts.md section 7, "Link rule"),
  so no app carries link code of its own. A page without Mithril (one its
  server writes whole, such as the terminal's) draws the failure state with
  the same module's `mountFailureState`, which the page kit
  (`/_static/workspace_theme.css`) styles, in a `<script type="module">` (a
  dynamic `import()` works too: the shell greets a page again when it
  connects, even after its frame's `load`); the page kit draws its See
  details with the library's chevron. A page built with this library
  that draws plain DOM (the Screen's overlay) mounts `FailureState` with
  `m.mount` instead, never `m.render`: its ask button clears "Asking an
  agent…" with `m.redraw()`, which reaches only roots set up with `m.mount`.
  A page without Mithril tells a failed action with `mountToast`, the
  plain-DOM sibling of `Toasts`, which the page kit styles too: one lasting
  toast at a time in a live region at the foot of the page (`show` replaces
  the one up, `dismiss` takes it down), its sentence beside a close button,
  its "See details", an optional `action` (pressing it dismisses the toast),
  and the remedies by `mountFailureState`'s rule, the first button primary and
  the rest secondary in the dark surface's pair; a delivered ask takes the
  toast down, a refused one leaves it up.

  ```js
  import { connectToShell, mountFailureState, mountToast } from "/_static/app_contract.js";

  let failed = null;
  let toast = null;
  const connection = connectToShell({
    onHandshake: () => {
      failed?.redraw();
      toast?.redraw();
    },
  });
  failed = mountFailureState(document.getElementById("failed"), connection, {
    failure: { message: "The terminal couldn't start.", details: output, isHelpOwed: true },
    action: { label: "Try again", onclick: () => location.reload() },
    fillsWindow: true,
  });
  toast = mountToast(document.getElementById("toasts"), connection);
  toast.show({ failure: { message: "A new terminal couldn't be opened.", details, isHelpOwed: true } });
  ```

  `src/element_reference.ts`, `src/context_menu_rows.ts`, and
  `src/context_menu.ts`: the element context menu
  (`docs/system/blueprint/element-reference-menu/`): the JSON description of
  a right-clicked element under a random `REF-<id>`, the menu's rows (a page's
  own, which may be actions with an icon and a tone, check rows, and submenus,
  then the browser's own edit, link, and image rows, then "Copy reference",
  "Explain...", and "Modify..."), and the installer every page runs (it leaves
  the native menu, the Imbue Studio desktop app's or a browser's, the
  right-clicks that menu answers better, the plan's section 11), built into the
  module every app serves at `/_static/context_menu.js` with its framework-free
  renderer for pages without Mithril, which draws every row kind in the
  workspace theme's colours (`src/components/contextMenuOpener.ts` is
  the opener a Mithril page hands it, backed by the shared Menu); `src/embed.ts` and
  `src/embed-contract.d.ts`: the Imbue Studio embed contract (the vendored source is
  aliased by each app's vite config); `src/terminalFocus.ts`: the focus grant
  the shell sends a framed page.
- `src/themes/`: a page's side of workspace themes
  (`docs/system/blueprint/workspace-themes/`): `parts.ts`, the contract's part
  names and the attributes that mark an element as one; `themeClient.ts`, which
  wears the theme the shell names (`shell:theme`) and remembers it unless it is
  a preview; and
  `themeBoot.ts`, the Vite plugin whose inline script wears the remembered theme
  before a page's first paint. The themes themselves are folders under
  `system/themes/`, not part of this library.
- `src/page/`: the page kit, built by the shell's frontend into
  `/_static/workspace_theme.css` and `/_static/workspace_theme.js`, which a page
  built as plain HTML loads to wear the workspace's theme.
- `src/links.ts`: what a link means in the workspace
  (`blueprint/workspace-link-routing/` in the mngr repo): `classifyLink` calls a
  link external, a file (a `file:` URL on this machine), a local URL, one of
  this workspace's app addresses
  (an address on its share domain included), another workspace's, or
  unroutable, and `externalLinkMessageType` names the message an external link
  becomes (`open:web`, or `open:<scheme>`: `open:mailto`, `open:tel`,
  `open:slack` for a custom-scheme link). The shell classifies every link
  handed to it with it, and the chat every link of a message it renders; its
  test holds its external and custom-scheme rules (the app contract's
  `isExternalUrl` and `isCustomSchemeUrl`) to the desktop app's (the vendored
  `link-externality-vectors.json`).
- `src/keybindings.ts`: the browser side of the keybinding chord grammar the
  `workspace_profile` library defines (the user-profile-state spec in the mngr
  repo, section 10): `chordFromKeydown` spells one keystroke canonically,
  `keydownMatchesChords` and `keydownMatchesAction` match it against the chords
  an app's backend resolved at `/api/keybindings/me`, which the apps re-fetch
  on the `shell:keybindings-changed` message of `src/app_contract.ts`; its
  contract test holds the named-key vocabulary to the desktop's (the vendored
  `workspace_profile_contract.json`).
- `src/character/`: the imbue character, the workspace's default avatar, which
  is a rig running in the page rather than a picture (`docs/system/avatar-designs.md`):
  the spring rig and its blob path (`rig.ts`, `spring.ts`, `blobPath.ts`), the
  poses that drive it (`poses.ts`), the frame loop that paints it
  (`characterView.ts`), and `ImbueCharacter.ts`, the Mithril component the shell
  draws as the avatar and the chat draws as the agent's character in a first
  run's welcome. Its fill and the room a still picture leaves around it are
  plain values in `appearance.ts`, which imports nothing, so the shell's
  build-time generator of the still reads them without the component.
- `src/onboarding_pointers.ts`: the words of the two onboarding pointers more
  than one app shows (building an app, connecting some data), which the chat's
  new-chat suggestions and the onboarding checklist both send, so they are
  written once.
- `src/download.ts`: `startDownload`, how the workspace's own pages download a
  file of their own origin: by loading it in a hidden frame rather than through
  a `download` link, whose request the browser sends without the workspace's
  session cookie when Imbue Studio frames the page, and reporting what the
  server said instead when it answers with something other than a file.
- `src/search.ts`: `matchesQuery`, the one text match of the workspace's
  typeaheads (every whitespace token of the query occurring in one of the given
  texts, case-insensitively), which the desktop's launcher, the Getting Started
  page's search, and the chat's send picker narrow their lists with.
- `src/testing/`: what a Mithril view test needs beyond jsdom, imported by every
  frontend's view tests: `dom.ts` (the `requestAnimationFrame` polyfill, imported
  before mithril), `mount.ts` (`mountView` and `unmountViews`), and `tap.ts`
  (`tap`, the pointer and mouse events a browser sends an element for one
  touchscreen tap).

```bash
cd system && npm ci      # every frontend's dependencies
cd system && npm test    # every package's tests, this one's included
cd system && npm run lint && npm run format:check && npm run typecheck   # eslint, prettier, tsc
cd system/libs/workspace_ui && npx vitest run
```
