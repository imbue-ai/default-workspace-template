Two changes for a workspace that has just started.

- caddy keeps trying a registered service's backend that refuses the connection for three seconds (`lb_try_duration`) before it answers the loading page, which reloads itself only after three. A request that arrives while an app is still binding its port now waits for the app.

- The gateway fetches the accounts broker's signing keys as the share stack starts, so the first login no longer waits on that fetch. A fetch that fails is left to the first login.
