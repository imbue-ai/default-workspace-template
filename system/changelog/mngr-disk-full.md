The shell's supervisord program runs its entry point directly; the shell now registers its own registry row (and keeps starting when the disk is too full to write it). `uv.lock` picks up the new `disk-headroom` dependency of `app-manifest` and the chat app. A new `disk_ballast` supervisord program keeps the disk ballast (see `system/libs/disk_headroom`).

Claude agents get `cleanupPeriodDays = 3650`, so claude no longer deletes session files older than 30 days, which are the history the chat app shows and the record of the work done.

The mngr pin moves to current mngr, which logs `mngr observe`'s per-poll discovery lines at TRACE instead of DEBUG (about 94% less mngr file log on an idle workspace).
