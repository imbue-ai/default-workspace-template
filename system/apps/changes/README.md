# changes (the app)

Changes shows, in plain English, what changed in the workspace, one app at a time, and who asked for it. The
design is the Changes spec (section 0 is the approved UI).

- An app list on the left, grouped Apps / Skills / Studio, alphabetical within a group, with a red badge counting
  what is new since the viewer last looked. It opens on the most recently changed app.
- Each change: its sentence, the time, who asked ("you" or their name), and Edit and Chat about this on hover.
- "Since" and "asked for by" filters above the list; hidden and undescribed changes under
  "N behind-the-scenes changes not shown · Show them".

It reads the notes agents write on their commits (`system/libs/user_changes`, on `refs/notes/user-changes` or the
ref `USER_CHANGES_NOTES_REF` names) over the primary checkout's history. Settings: `CHANGES_PORT`, `CHANGES_HOST`,
`CHANGES_REPO` (the checkout read; default the working directory), `CHANGES_BRANCH` (default `HEAD`), and
`CHANGES_DATA_DIR` (default `data/.apps/changes`, where each viewer's seen markers are kept).
