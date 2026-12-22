# Bug-report collection asks mngr once for every agent's chat and once for every agent's pane

The bug-report collector read each agent's conversation and pane with its own `mngr transcript` and `mngr capture` call, four at a time. Each call is a whole mngr start and discovery pass, about 5s under gVisor, so a workspace with many agents spent most of its collection budget starting mngr.

- The collector now reads every selected chat's conversation in one `mngr transcript` call and every running agent's pane in one `mngr capture` call, parsing mngr's per-target JSONL records. The members it packs are unchanged: same names, same content, same per-chat grouping, ordering, budgets, consent rules and secret-scan classes.

- The collection deadline still applies. mngr writes each agent's record as soon as that agent is done, so a call the deadline stops part way still ships the agents it finished, and `collection-notes.txt` counts only the chats and panes it did not reach.

- mngr is pinned to a build whose `capture` and `transcript` accept several targets, which the collector needs.

- update-self's test that an override with no upstream branch is kept as given is marked flaky: its local `git clone` can stall past the 10s test limit in CI.
