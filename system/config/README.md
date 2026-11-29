# system/config/

Tracked workspace configuration:

- `parent.toml` - The upstream template repository this workspace pulls
  updates from (used by the update-self skill).
- `doorway.toml` - The version of the machine's doorway this release of the
  template was released with (`version = "X.Y.Z"`), or none. A workspace's
  update asks its machine for the version the release it is updating to
  names, before it changes anything in the workspace (the update-self skill's
  `update-machine` step). A release names a version only once that version is
  on the release channel the template is released to.

Configuration written at runtime (backup settings, GitHub sync) lives in
`data/system/` instead, so it can never be committed by accident.
