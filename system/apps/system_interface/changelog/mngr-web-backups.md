- The backup state (`GET /api/workspace/backups`) also answers `runs` (how the backup runs stand, and when one last succeeded or failed) and `settings` (how often they run).

- `POST /api/workspace/backups/runs` starts a backup now, and `PUT /api/workspace/backups/settings` sets how often backups run, from 15 minutes to 7 days.

- `GET /api/workspace/backups/snapshots` lists the workspace's backups, newest first.

- A backup can be downloaded as a zip: `POST /api/workspace/backups/export` reserves the download and `GET /api/workspace/backups/export?export=<id>` streams it, one download at a time. It is refused while a desktop backup operation holds the workspace, and when the workspace has under 1 GiB of free disk to prepare it with.
