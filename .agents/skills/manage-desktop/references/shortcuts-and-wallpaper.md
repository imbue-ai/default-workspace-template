# Shortcuts, the wallpaper, and desktops themselves

## Contents

- Shortcuts
- The wallpaper
- Creating, renaming, reordering or deleting a desktop

## Shortcuts

Each desktop's backdrop carries **shortcuts**: one per (app, launch path), in
grid cells. A shortcut runs its launch path in `focus` mode (raise the app's
most recent window, opening one only when it has none) or `new` mode (always
open one).

A new desktop is seeded with the shortcuts of every app: each
`default_shortcut` its manifest declares (one table, or several as
`[[default_shortcut]]`; each may be a launch path that takes typed text), or,
when it declares none and a program runs it, its first launch path taking no
text (its first of all when every one takes text), focusing. An app that
registers after a desktop was made (one you just built included) has its
shortcuts added to every desktop once: there is no need to add them by hand,
and one taken off after that stays off. A shortcut of an app that is no longer
registered (one a release retired) is taken off every desktop. The user can
also add or remove one of an app's own shortcuts by right-clicking its row in
the launcher, or the app's first one from the taskbar.

```bash
# The target client's active desktop's shortcuts: app, launch path, mode, cell.
uv run --no-sync workspace-layout shortcuts

# Add the docs app's "open" to Research's backdrop, always opening anew, in column 2 row 0.
uv run --no-sync workspace-layout shortcut set docs open --mode new --cell 2,0 --desktop "Research"

# Move it, or take it off.
uv run --no-sync workspace-layout shortcut move docs open --cell 3,0 --desktop "Research"
uv run --no-sync workspace-layout shortcut remove docs open --desktop "Research"
```

`shortcut set` refuses an app or launch path the registry does not declare.
The three `shortcut` ops print the desktop's shortcuts as they stand afterwards
on stdout.

`--desktop` switches the target client onto that desktop for every op,
`shortcuts` included, so to look at another desktop's shortcuts without moving
anyone, read them off `desktops`, which lists every desktop's shortcuts.

## The wallpaper

A desktop's wallpaper is a bundled image (`GET /api/wallpapers` on the shell
lists the ones that ship), a file under `data/.apps/system_interface/wallpapers/`,
or none:

```bash
uv run --no-sync workspace-layout wallpaper bundled arcs --desktop "Research"
uv run --no-sync workspace-layout wallpaper none
```

## Creating, renaming, reordering or deleting a desktop

These have no `workspace-layout` op. The user does them from the taskbar's
overview (the four-squares button) or the backdrop's context menu; an agent
uses the shell's REST routes, which the `system_interface` README
(`system/apps/system_interface/README.md`) documents:

- `POST /api/desktops` with `{"name"}` creates one;
- `POST /api/desktops/<id>/settings` with `{"name"}` renames one;
- `POST /api/desktops/order` reorders them;
- `POST /api/desktops/<id>/delete` deletes one.

A desktop a visitor created through the route is theirs (its `owner`); the
owner's carry none.
