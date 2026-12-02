- `system/config/doorway.toml` is new: the one file in which a release of the template names the version of the machine's doorway it was released with (`version = "X.Y.Z"`). A workspace's update reads it from the release it is updating to and asks its machine for that version first. It names no version yet, so an update asks nothing of its machine.

- `system/config/README.md` and `docs/system/workspace-internals.md` list the file.
