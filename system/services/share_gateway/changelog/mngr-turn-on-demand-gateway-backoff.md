- The gateway mints its relay (TURN) credential only when the Screen service asks for relay servers (`GET /connect-info?relay=1`) and it holds none with half its life left, instead of at stack start and every half hour after. A share nobody views through a relay asks the connector for no credential (before: 48 a day per shared workspace, against the account's daily limit). Requests during a mint share its one call, and the five-minute wait after a refusal outlives a rebuilt stack.

- A full or read-only disk no longer ends the gateway: a step the workspace's own disk or ports refuse is a failed attempt on the 15s-to-15m schedule, reported in `status.json`. Before, a Caddyfile that could not be written killed the process, and every supervisord restart asked the connector for the assignment and a credential. The share's TLS key is written whole or not at all, so a write the disk refused leaves no partial key that no later start could read.

- A stack that goes down within five minutes of coming up (caddy exiting at once) is rebuilt on that schedule, not on every tick.

- The schedule survives a restart of the gateway: each attempt is recorded in `data/.state/share_gateway/start_attempts.json` before the connector is asked for anything, and an attempt that cannot be recorded is not made.
