# Design system rollout

## Refined prompt

I have a new design system specced out and outlined in studio-design-system/design-spec (locally here and as open PR) — let's bring this into Studio template. The birds eye view of the goals:

* Supersedes the #1120 draft: start fresh from main on the new spec, reuse its useful pieces (theme migration, workspace-colour wiring, System Monitor rebuild) and lean on its sister mngr-internal#3004 for Studio sending the colour; close #1120
* Scope is the workspace only; Imbue Studio's own screens and Datalib stay as they are
* Ships in one release: tokens, library, every app and the migrations together
* The release waits for all three passes (convert, cleanup, remaining pieces)
* The template becomes the source of truth: the values defined in code are the spec, a SPEC.md in `docs/system/` is usage guidance for agents, and the Style Guide app is the live reference with the colour picker; the design repo keeps exploration only
* Reviewed both ways: a before/after gallery of every app and surface (Standard plus both retro themes, a few workspace colours) and live in a staging workspace
* Phone and touch layouts are converted and reviewed alongside desktop
* The agent guidance moves with it: build-app and update-app teach the new tokens and components (user apps stay in the system by default), create-theme writes against the new names and colour keys, and the themeable-apps and app-icons docs are updated

1. 99.99% of the usage of custom or inline styling across Studio apps and surfaces

* Two rules: the apps Studio's authors build are held strictly to the system; apps users build, and users' changes to Studio, follow the system by default but may leave it when the user says so
* How a user's choice to diverge is recorded is deferred until the base is in; a line-level "intended" mark is the likely shape
* The strict check runs only in the template's own testing, never in users' workspaces, so users never meet our rules
* The strict check is a test that reads the source and fails on any raw value outside the tokens, with a central allowlist file giving each exception's reason

2. make sure most of the components apps use come from a common library shared across all of the studio apps (ofc that means add new components likely)

* The library grows beyond the spec's primitives to shared patterns (page header, list/table row, empty state, sidebar, toolbar, stat tile, switch) as apps come in; order: convert to the new system, then a big cleanup of what already uses the library, then the remaining pieces and how they break into reusable parts

3. convert the apps that have not been built with components into using components

* Screen, System Monitor, Terminal's wrapper pages and the page kit for user-built apps are all converted; Terminal goes last
* The page kit dresses plain HTML as the same components (classes and parts, no JavaScript); moving individual plain apps to Mithril is decided one by one later

4. seriously double check that we're not letting any custom sizings colors shapes through for no reason

* The spec's open items (shadows, chat bubble and composer radii, icon strokes, focus on a filled segment, the launcher's right edge) are decided during the work and written back into SPEC.md as they're settled

5. make sure themes and users custom changes survive this update

* The primary colour is Studio's workspace colour; Courage brown is the default until it arrives
* Only the default theme takes the workspace colour; any theme may opt in, and Classic Mac and Windows 2000 don't
* The default theme is shown as "Imbue"; its id stays `standard`
* Fonts: Atkinson Hyperlegible Next and Mono are bundled; Diatype is added later
* Themes move to the new names once: Classic Mac and Windows 2000 by hand, user themes rewritten at boot, colours that can't carry over reported, old names dropped
* Classic Mac and Windows 2000 take the new structure (heights, type roles) and keep their colours and chrome; where that drifts too far from today, they're pinned to their current look instead
* User-built apps keep working through a compatibility block in the page kit; the lint flags old names and the agent renames them when it next edits that app; for built-in apps the user edited, the update applies the same renames to the user's side of a conflict before merging

## Overview

- Bring the Workspace design system from `studio-design-system/design-spec` (PR #4) into the template. The values in code become the spec, and `docs/system/` carries usage guidance for agents.
- Start fresh from main and replace the #1120 draft. Reuse its theme migration, its workspace-colour wiring (paired with mngr-internal#3004) and its System Monitor rebuild, re-aimed at the new tokens. Close #1120.
- One colour in, everything out: Studio's workspace colour drives the default theme's whole palette (Courage brown until it arrives). Every other colour, state, size, radius, shadow, duration and layer is a named token.
- Two rules. Studio's own apps are held strictly to the system by a check that runs only in the template's own testing. Users' apps and users' edits to Studio stay in the system by default, and are never blocked by our rules.
- One release, built in three passes: convert everything to the new tokens, clean up what already uses the library, then bring in the remaining apps and break out reusable pieces. Themes, user apps and user edits survive through one-time migrations and a compatibility block in the page kit.

## Expected behavior

**What users see**

- A workspace opens in the new look: warm neutrals, the workspace's own colour on main actions, focus and selection, and a teal-family accent on the send button, links and the user's chat bubble.
- Changing the workspace colour in Studio recolours the default theme live. Before Studio sends one, the workspace shows Courage brown.
- Any text on the primary colour stays readable: it flips between near-white and near-black on its own. A very pale or very bright pick is nudged to the nearest readable lightness.
- The default theme is called "Imbue" in Desktop settings. Classic Mac and Windows 2000 keep their own colours and chrome. They take the new heights and type roles only where that stays close to today's look.
- Text is Atkinson Hyperlegible Next, with Hyperlegible Mono for buttons, controls and literal text. It looks the same on every computer, because it no longer depends on system fonts.
- The look is consistent across apps:
  - **Heights:** buttons, fields, dropdowns, the launcher field and its rows, title bars and taskbar entries are 34px.
  - **Menus:** rows are 32px with 16px icons and read as body text.
  - **Radii:** the same seven everywhere.
  - **Shadows:** the same three everywhere.
- **Hover and pressed:** everything with a hover also has a pressed state. Hover and pressed colours are computed from the colour underneath, and a pressed solid button also moves down 1px.
- **Disabled and dimmed:** disabled things are 40% opacity everywhere. Inactive-but-working things (an unfocused window's title and icon, a minimised taskbar entry, a stopped chat) are 70%.
- **Focus:** always a 2px ring in the selection colour. It sits on the edge for bordered controls, clear with a 2px gap for filled or bare ones, and inside for rows and segments. An invalid field's edge and ring are red.
- **Badges, banners and toasts:** badges come in four tones (neutral, success, warning, danger), on pale fills with no coloured border. Banners and toasts are one component: a banner sits in the page on a pale fill, and a toast floats on the dark surface.
- The tray's person and agent cards are menus, the same as every other menu.
- Screen, System Monitor and Terminal's pages look like the rest of the workspace and use the same controls.
- Phone and touch layouts follow the same system, with 44px touch targets.
- The Style Guide app is the live reference: every token, type role, scale and shared component on one page, with a colour picker that previews any workspace colour.

**What happens to existing work on update**

- A theme a user made is rewritten once, at boot, to the new token names. Colours that can't carry over exactly are reported to the user rather than silently changed. A theme with uncommitted edits is rewritten but left uncommitted.
- An app an agent built keeps working unchanged: the page kit still answers to the old token names. Its look moves with the new values (the new neutrals, the user's colour).
- When an agent next edits such an app, the lint flags the old names, and the agent renames them as part of that edit.
- If a user changed a built-in app, the update applies the same renames to the user's side before merging. A rename alone never causes a conflict.
- A user's custom styling (their own colours or sizes in their own app, or in a built-in app they changed) is kept. Nothing in their workspace fails because of our rules.

**What agents do**

- New apps are built on the shared library or the page kit and use only tokens. Agents stay inside the system unless the user asks for a look of their own.
- When the user does ask, the agent uses the custom value. How that choice is recorded (likely a line-level "intended" mark) is settled after the base lands.
- New themes are written against the new token names and the colour keys. A theme can opt in to the workspace colour.

**What Studio's authors meet**

- The template's own tests fail on any raw colour, size, radius, shadow, duration, layer or inline style in built-in apps or the shared library. The only exceptions are entries in one allowlist file, each with its reason (app artwork, the terminal palette, the character art).
- The check never runs in users' workspaces.

## Changes

**Tokens and the colour recipe**

- Replace today's `--c-*`, type, radius, motion and z-index tokens with the spec's set, defined once in the shared library:
  - colour keys, twelve-step families, 36 colour tokens and computed states
  - eight type roles plus literal, with the rounded line-height rule
  - sizes, radii, shadows, focus, opacity, durations and easings, and layers
- Remove the copies in the page kit's stylesheet and the desktop's default theme file. Each reads the shared definitions, so there is one name per value and no aliases inside built-in code.
- Rename the Tailwind theme mapping to the new names and rename radii by value, not by name (today's `md` 6px becomes `sm`, and so on). Remove the utilities the spec drops: `quiet`, the overline, the 13px reading size and 600 weight.
- Derive the six colour keys from the workspace colour on the server, porting `color.js` and reusing #1120's Python port of the OKLCH maths. Every app serves them as a small stylesheet.
- Keep the shell's reading of Studio's colour label (from #1120, with mngr-internal#3004), retargeted to the new keys. Move the mngr pin when that change is released.
- Bundle Atkinson Hyperlegible Next and Mono (OFL), and leave a slot for adding Diatype later.

**Theme contract and themes**

- Bump the theme rules to version 2 with the new token names, and make the validator name the new token for each old one.
- Remove from the theme variables the `--desk-*` entries the spec turns into internal constants (thresholds, grid maths, content widths, phone geometry). The themeable ones default to system tokens.
- Wire `--desk-toast-radius`, which nothing reads today.
- Add a theme-level choice to take the workspace colour. The default theme opts in, and Classic Mac and Windows 2000 do not.
- Show the default theme as "Imbue" (the id stays `standard`).
- Port Classic Mac and Windows 2000 by hand to version 2. They take the new heights and type roles where those stay close; anything that drifts too far is pinned to today's look.
- Run a boot-time migration (from #1120) that rewrites each version-1 theme in `themes/` once, reports colours that can't carry over, and commits the rewrite unless the theme had uncommitted changes.

**Shared library**

- Rebuild the existing components to the spec: button, field, dropdown, menu, segmented control, badge, banner/toast, tooltip, modal/dialog, coach mark and icons. Remove Button's `quiet` and Badge's `accent` tone.
- Add the spec's missing primitives: checkbox, switch, card, and a menu header slot with section-label rows.
- Over the three passes, add the shared patterns more than one app repeats: page header, list/table row, empty state, sidebar, toolbar and stat tile. Each pattern is promoted when the conversion shows it's shared.
- Use the four icon sizes (12, 14, 16, 20) everywhere; app artwork stays outside the scale.

**Page kit (plain-HTML apps)**

- The page kit's stylesheet dresses plain HTML as the same components through classes and theme parts, with no JavaScript, so a plain page matches a library app.
- Add a compatibility block that maps the old `--c-*` names to the new tokens, for apps agents built in users' workspaces.
- Extend the theming lint so it flags old token names alongside literals.

**Apps (three passes, one release)**

- **Pass 1, convert:** move every app on the library to the new tokens, type roles, sizes, radii, states, focus, motion and layers, following HANDOFF.md's old-to-new tables:
  - the desktop shell: title bar, taskbar, launcher, tray, Overview, phone layout and touch mode
  - Chat (including the first-run overrides)
  - Files, Routines, Getting Started, the Onboarding checklist and the Style Guide
- **Pass 2, cleanup:** remove every raw value, arbitrary Tailwind value, hex/rgb colour and inline style left in those apps. Rebuild hand-built pieces on library components (for example, the tray cards become menus and the handoff notice becomes a banner).
- **Pass 3, remaining apps:**
  - System Monitor gets a frontend on the shared library (from #1120).
  - Screen's controls and toolbar move onto the library.
  - Terminal's wrapper pages move onto the page kit, last.
  - Whether a plain app should later move to Mithril is decided app by app.
- Settle the spec's open items as each one comes up, and write them into the code and SPEC.md:
  - the shadows for a flatter Imbue theme
  - chat bubble and composer radii
  - icon stroke widths
  - the focus ring on a filled chosen segment
  - the launcher field's right edge
- The Style Guide becomes the live reference, with the colour picker previewing workspace colours.

**Keeping users' changes**

- The update applies the token and class renames to the user's side of any built-in file they changed, before merging, so a rename never conflicts by itself.
- User-built apps are not rewritten. The page kit's compatibility block keeps them working, and the agent renames old names when it next edits the app.

**Enforcement**

- Add a test, run in the template's own testing only, that reads the shared library and every built-in app's source and fails on any raw colour, size, radius, shadow, duration, z-index, arbitrary Tailwind value or inline style.
- Keep one central allowlist file in which each entry names the file, the value and the reason.
- Make sure the check never runs in a user's workspace test gate.

**Docs and agent guidance**

- Add `docs/system/design-system.md` (SPEC.md adapted) as usage guidance. It points at the code for the values.
- Update `docs/system/themeable-apps.md` and `docs/system/app-icons.md` to the new tokens.
- Update build-app and update-app: new tokens and components; user apps stay in the system by default; a custom look only when the user asks.
- Update create-theme to the version-2 names, the colour keys and opting in to the workspace colour.
- Keep make-theme-icon in step with any icon-token changes.
- Write up the design repo's `design-spec/` as exploration only, with the template as the source of truth.

**Review**

- A before/after gallery of every app and surface, desktop, phone and touch: the default theme at several workspace colours, plus Classic Mac and Windows 2000. It's reviewed before merge.
- A live review in a staging workspace built from the branch, including a workspace colour change, a migrated user theme and an agent-built app on the compatibility block.
