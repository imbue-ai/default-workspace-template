# Per-person desktop icons

Status: draft (2026-12-14).

"Icon" here is what the code and the other desktop documents call a **shortcut**: an entry on the backdrop that runs an app's launch path, in one grid cell.
This plan uses "shortcut" from here on.

## Overview

- A shortcut stops belonging to a desktop and belongs to a **person**: each person has exactly one list, drawn on every desktop they own.
- Today a person with several desktops keeps several independent lists, and every path that makes a desktop (the default one, a new one, a visitor's) has to seed, copy, and record shortcuts. Only a desktop's owner can change its shortcuts in the interface already, so the per-desktop split buys nothing.
- One rule replaces the per-desktop ones: **a backdrop shows the shortcuts of the desktop's owner, and you change them only on your own desktops.** An owner with no list on file shows the workspace owner's.
- Everything else stays where it is: the shortcut itself (target, mode, cell), the grid and its render-time fitting, the gestures and menus, the workspace-wide record of default shortcuts already offered, and the rest of a desktop (wallpaper, theme, windows; colour and glyph are left for a separate clean-up).
- The switch is a one-time conversion. The old per-desktop lists stay in `desktops.json`, frozen, for one release so a rollback still shows shortcuts, and are removed under a dated cleanup note around late February 2027.

## Expected behavior

**Your own shortcuts**

- Your shortcuts are the same on every desktop you own.
- Adding, moving, removing, or changing the mode of one shows on all your desktops and on your other screens at once.
- A new desktop shows your existing shortcuts. It is no longer given a fresh default set.
- A stored cell is still fitted to each screen's grid when drawn, and drawing never rewrites it.
- The phone layout is unchanged: it draws no shortcuts.
- The menu labels stay "Add to desktop" and "Remove from desktop".
- There is no reset action. A removed shortcut is added back from the launcher's or the taskbar's right-click menu, as today.

**Other people's desktops**

- Viewing somebody else's desktop shows that person's shortcuts, read-only, and follows their changes live, as today.
- "Add to desktop" is refused while viewing, like run, move, and remove. Today it puts the shortcut on the other person's desktop.
- A desktop whose owner has no shortcuts on file (one a visiting agent created) shows the workspace owner's, read-only.
- A left-behind desktop still shows the shortcuts of the person who left.

**People arriving and leaving**

- A fresh workspace's owner starts with the standard set: every app's default shortcuts in launcher order.
- A person with no shortcuts of their own on file is shown the workspace owner's, arrangement included, and follows the owner's changes. This is what a person arriving for the first time sees.
- Their first change (an add, a move, a removal, a mode change) gives them a list of their own, starting from the owner's as it stands at that moment. The two lists are independent from then on.
- Arriving writes nothing: there is one rule for a person with no list, not a copy on arrival beside it.
- A visitor who returns after their desktop was deleted keeps their own shortcuts. Only the desktop is made again (wallpaper and windows from the owner's first desktop).
- The shortcuts of a person who has left stay on file, like every other per-person record. Nothing deletes them.
- The workspace owner is one person, whichever of their two keys they arrive under (before and after the workspace is shared).

**Apps coming and going**

- An app that registers has its default shortcuts added once to every person's list, at the next free cell, and recorded as offered.
- A recorded shortcut is never offered again, so one a person removed stays removed.
- A list that is still exactly the standard arrangement is laid out again in launcher order when an app registers late. This is the existing rule, now per person.
- An app that is no longer registered has its shortcuts dropped from every person's list.
- If such an app registers again, its shortcut returns for everyone, including a person who had removed it while others kept it. This quirk exists today across desktops and carries over.

**Agent commands**

- `workspace-layout shortcuts` and `shortcut set|move|remove` act on the person behind the target screen: the screen that messaged the agent, or the one `--client` names, connected or not.
- `--desktop` is no longer accepted on those four commands, and they no longer switch anybody's desktop.
- A screen with no person on record counts as the workspace owner's.
- `workspace-layout desktops` stops listing shortcuts under each desktop. It gains nothing about people.

**Update and rollback**

- On the first start after the update, each person's list becomes the list of the first desktop they own, in display order. The lists on their other desktops are not carried over.
- The conversion is silent.
- A known visitor who owns no desktop at that moment has no list, and is shown the workspace owner's like anyone else without one.
- The old lists stay in `desktops.json` exactly as they stood at conversion. A desktop created afterwards carries an empty one. Nothing reads them, and they are sent to no page or listing.
- After a rollback, the older version reads the file as before and shows the frozen lists. It re-adds nothing, because the offered record is the same file it always read.
- After a rollback and a second update, the conversion does not run again: the per-person record wins, and edits made while rolled back are lost.
- A state directory restored from before the change, which holds no per-person record, converts as a first update does.
- Shortcuts do not travel when a workspace is moved to a new one, as today.
- A page left open across the update cannot edit shortcuts until it is reloaded, because the routes it calls are gone.

## Changes

**Stored state**

- A new per-person shortcut record beside `desktops.json`, keyed by person, with the workspace owner in one slot under either of their keys.
- `default_shortcuts_offered.json` keeps its format and meaning. Its rules are re-anchored from "any desktop" to "any person's list", including the rule that starts the record over when no list stands.
- A desktop no longer means "windows and shortcuts". Its stored record keeps the old list only as a frozen leftover for one release, marked with a dated cleanup note.
- A one-time conversion builds the per-person record from the desktops, and runs only while no such record exists.

**Shell behavior**

- Seeding, offering a late app's shortcuts, and dropping an unregistered app's shortcuts work over people's lists instead of desktops.
- Creating a desktop no longer seeds, copies, or records shortcuts. This covers the default desktop, a new desktop, and a visitor's desktop.
- A visitor's desktop is still made from the owner's first desktop for its wallpaper and windows.
- A person's list is created by their first edit, from the workspace owner's as it stands then. Until then they have none and are shown the owner's.
- The editing rules are unchanged but apply to a list rather than a desktop: one shortcut per app and launch path, displacement on a move, and the next free cell.

**Routes and live updates**

- The three per-desktop shortcut routes are removed outright.
- New routes act on the requester's own list, following the pattern the keyboard settings use.
- A desktop sent to a page, a listing, or an agent command's answer no longer carries shortcuts.
- Every person's shortcuts reach every screen with the first load and again after any change, so a viewer follows the viewed person live.

**Agent commands**

- The four shortcut commands resolve a person from the target screen instead of a desktop.
- `--desktop` is removed from them, along with the desktop switch it caused.
- Their answer is the person's shortcuts rather than a desktop.
- The `desktops` listing drops the per-desktop shortcut list.

**The page**

- The page keeps shortcuts by person rather than on each desktop.
- The backdrop draws the list of the active desktop's owner, falling back to the workspace owner's.
- Every edit acts on the viewer's own list.
- "Add to desktop" joins the edits refused while viewing.
- The menus that offer "Add to desktop" or "Remove from desktop" check the viewer's own list.

**Written references**

- The desktop design documents: `concepts.md`, `contracts.md`, and `plan-desktop-interface.md`, wherever they say a desktop holds shortcuts, including decision 4 of the concepts.
- The shell's README and the `workspace_layout` README.
- The agent guide for desktops: the `manage-desktop` skill and its shortcuts reference.
- The example command in `docs/system/specs/window-bound-resources.md`.

**Tests**

- The existing shortcut tests move with the behavior: the store, the editing rules, the routes, the agent commands, the page's store, and the end-to-end suite.
- New cases: the conversion, a file the older version can still read, a person with no list following the owner's until their first edit, a returning visitor, and the viewing rules.

**Not changing**

- A desktop's `color` and `glyph`.
- The wallpaper and the theme, which stay per desktop.
- The phone layout.
- The move-workspace flow.
