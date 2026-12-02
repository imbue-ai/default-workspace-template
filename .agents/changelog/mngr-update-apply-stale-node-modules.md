- update-self's apply now treats `system/node_modules` as stale when it lags `package-lock.json`, not only when it is missing. It compares npm's own record of the installed tree (`node_modules/.package-lock.json`) with the lockfile. A build, in the forward apply or a rollback, now reinstalls first instead of failing on a dependency the lockfile added.

- An apply that installs the worker's prebuilt bundles still skips `npm ci` before the restart. Once the update is live and healthy, it now reinstalls `node_modules` if they lag the landed lockfile, and an apply that keeps a rollback point does so before offering the rollback. This step can be shed under memory pressure, and a failure only prints a warning; the next build-time check reinstalls it.

- The update lead escalates a step of the update that broke, whatever it believes caused it, unless it can name the workspace's own commit that did. After fixing a failed apply's cause by hand, it may retry the apply once.
