This release names the doorway it was released with: `system/config/doorway.toml` says `version = "0.1.0"`, the doorway's first release, which is on the stable, beta and alpha channels. A workspace's update to this release asks its machine for that version before it changes anything in the workspace, and a pool host baked from the release's tag has it installed.

mngr is pinned to the public mirror of the commit the minds 0.11.0 desktop app is built from, so a workspace runs the same mngr as the app that creates it.
