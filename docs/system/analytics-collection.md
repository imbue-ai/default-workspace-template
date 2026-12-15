# data/.imbue/analytics/ -- workspace analytics collection

Workspaces belonging to accounts on the **explorer plan** (and only those)
are periodically visited by Imbue's analytics collection service. This
directory is its footprint inside the workspace, and it exists so the whole
process is auditable from in here:

- **Nothing analytics-related ships in this template.** Roughly once an hour
  while the workspace is online, the collection service connects over SSH
  (with the same pool key that provisioned the workspace), writes the
  then-current collection script into `data/.imbue/analytics/`, and runs it
  there. The script you can read in this directory is exactly the code that
  last ran.
- `collect.py` (plus the `imbue/analytics/injected/` modules beside it): the
  collection script. All transcript redaction -- structural stripping of
  tool inputs/outputs, secret scanning with the workspace's pinned
  betterleaks/kingfisher binaries, and PII scrubbing -- runs here, inside
  the workspace, before anything leaves it.
- `cursors.json`: where each data feed's previous collection stopped
  (byte offsets into event logs, the last collected git commit).
- `collections.jsonl`: one appended record per collection run -- when, which
  sources, how much data, which script version. The service keeps a matching
  server-side audit record for every attempt.

Collection is revocable at any time: remove the pool key's line from BOTH of
the workspace's authorized_keys files -- this workspace's sshd reads
`~/.ssh/authorized_keys` and `/root/.ssh/authorized_keys` (see
`/etc/ssh/sshd_config.d/60-workspace-root-keys.conf`), and the pool key is
listed in each -- and collection simply fails and the workspace is skipped
(this may affect explorer-plan benefits). Leaving the explorer
plan stops collection at the next poll; workspaces on other plans, local
workspaces, and self-hosted workspaces are never touched.

Two of the feeds the script reads are written by this template's own
services, whatever the plan: the share gateway's per-minute request counts
(`events/gateway_requests/events.jsonl` under the services agent: which app,
who asked, read or write, allowed or why not, never a path or an address;
`system/services/share_gateway/README.md`) and the shell's `window_opened`,
`window_closed` and `window_input` client-activity events (which app a window
was opened or closed on, and which app you or a visitor interacted with in a
given minute: the app and the window, and whether the client was yours or a
visitor's, never the path, the title, or what was typed or clicked). The gateway's per-request access log in
`data/.state/share_gateway/access.log` is yours alone and is never collected.

The script also reads the shell's onboarding events from the same
client-activity log: how the show-around tour ran (`tour_started`,
`tour_card_shown`, `tour_paused`, `tour_ended`: which card, what started the
tour, and whether it was finished or left), which entry of the onboarding
checklist was clicked and whether it was already done
(`checklist_item_clicked`), when each onboarding item became done
(`checklist_item_done`), when an app you built first became one you can open
(`user_app_built`: the app's name), when you first opened the workspace
(`owner_arrived`, written only in a workspace created on a release that
writes it, so an updated older workspace has none), which tile, template or app of Getting Started was
used, and whether its link to the repository was clicked
(`getting_started_action`: the tile's key, the catalog's own id of the
template or app, or a Showcase app's slug, never what you searched for, the message it starts, or the
repository's address), when
the first run's "connect an AI" page was shown and whether it was left with a
provider connected (`provider_step_shown`, `provider_step_done`), when an
AI provider was connected, signed in to again, or removed (`provider_connected`,
`provider_disconnected`: which kind of provider, how many are connected, the
account's number among that provider's accounts, and whether its credential is
a subscription's or an API key, never the account, its name, or its
credential), and which suggestion of the first conversation was picked
(`first_chat_suggestion_clicked`: the suggestion's fixed id, and whether the
pick was yours, never its words or an idea's name). It also takes a reading of
the workspace's onboarding state on each run: the tour's record, the times the
onboarding markers were set, whether the first run's provider page was
finished, how far the first conversation's opening script got and whether it
asked for the tour, which kinds of AI provider are connected and when each was
first and last signed in (never an account's name), and when you first opened
the workspace and last typed or clicked in it (never your email or account
id).

The script also reads how hard the machine is working, from what this
template's System Monitor sampler and memory guard already record
(`system/services/oom_priority/README.md`), plus a reading it takes itself:

- the per-minute CPU and memory averages in
  `data/.state/system-monitor/history.jsonl`;
- the busy-CPU and high-memory stretches and the ten-minute snapshots of
  which chats and programs hold the most memory
  (`data/.state/system-monitor/events/`), each with only its own figures. A
  chat is named by its agent id. A program is named only when this template
  provides it (its supervisord program exists in the template commit the
  workspace was created from or updated to; a template a user published does
  not count, only the commit of this template it was built on) or when it is
  a registered app, whose name the workspace-state snapshot already carries;
  any other program is reported only as "a user program";
- the memory guard's record of each process it stopped
  (`data/.state/oom_priority/events/shed.jsonl`): when, how much memory it
  held, its shedding priority, and whether it was an agent (and if so,
  whether that agent was a background worker). The process name is reported
  only when it is a common runtime (`claude`, `node`, `python3`, `chromium`,
  and the like), otherwise as `other`; the process id and the agent's name
  are never collected;
- one reading per collection run: CPU cores, memory total and available (as
  the machine and as the container see them), disk quota and free space,
  `/tmp` usage, uptime, and the kernel version.

What is collected and how it is redacted is specified in the mngr repo:
`specs/minds-analytics/disclosure.md` (the plain-language description) and
`specs/minds-analytics/redaction-contract.md` (the exact per-field
dispositions).
