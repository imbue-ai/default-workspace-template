# oom_priority

Makes out-of-memory situations in the container degrade gracefully instead of at
the kernel's whim. The actual memory watching and killing is done by
**earlyoom** (a small C daemon, run as a supervised service); this package holds
the small amount of Python that *steers* and *records* it.

## How it fits together

The workspace runs the [imbue-ai fork of earlyoom](https://github.com/imbue-ai/earlyoom)
(installed by `system/scripts/install_earlyoom.sh`), which picks its victim by
the kernel's "badness", computed from each process's `oom_score_adj` and memory:

    VmRSS + VmSwap + VmPTE + oom_score_adj * (MemTotal + SwapTotal) / 1000

Under gVisor the fork counts the sum of the `Anonymous:` lines in
`/proc/<pid>/smaps` in place of `VmRSS`: gVisor's `VmRSS` counts every page of
each range it has mapped, so each claude process would carry the whole claude
binary, which killing one of them does not free.

Upstream earlyoom reads `/proc/*/oom_score` instead, which gVisor serves as 0
for every process, so under gVisor it shed the largest process whatever its
band. On a Linux kernel (runc) the fork's order is the kernel's own. So the
whole priority scheme is just: set each process's `oom_score_adj` once, at
startup, into one of a few bands; one band point is worth MemTotal/1000 of
memory.

What MemTotal *is* depends on the container runtime. A local docker workspace
runs with the memory cap the template's `[providers.docker]` block sets
(`default_memory`, changeable per workspace with `mngr docker resize`). Under
gVisor (runsc, the default on Linux) the container's `/proc/meminfo` reports
that cap as MemTotal, so earlyoom's thresholds and badness scores are relative
to the workspace's own limit and shedding starts before the cgroup OOM killer
does. Under runc (the macOS fallback, and the create form's default runtime)
`/proc/meminfo` reports the whole machine, so the workspace publishes its own
cgroup's limit and headroom for earlyoom instead (see below). A resize while the
container runs changes the cgroup cap at once but a gVisor container's reported
MemTotal only after a restart. A lima workspace runs directly in its VM, so
MemTotal is the VM's own RAM (the lima create template's `--memory`,
changeable with `mngr lima resize`): earlyoom's thresholds follow the VM's
size, and a resize takes effect once the VM restarts at the new size.

Under gVisor, `/proc/meminfo` also misses the memory the runtime itself is
charged against the cgroup (0.3-0.9 GB on a gen-2 slice), so earlyoom's 10%
threshold can arrive only after the cgroup has killed the whole sandbox. A
gen-2 slice VM therefore publishes the cgroup's own limit and headroom into the
workspace's volume, and so does the VM of a cloud workspace (AWS, GCP, Azure,
Vultr, OVH: mngr_vps's `mngr-vps-container-meminfo.service`), and earlyoom runs
with `--host-meminfo /mngr-vol/.host-meminfo`
(`system/supervisord.conf.d/earlyoom.conf`), acting on
whichever of the two shows less headroom. A local docker workspace under runc
publishes the same file for itself: the `publish_cgroup_meminfo` program
(`bin/publish_cgroup_meminfo.py`, over `cgroup_meminfo`) reads the container's
own cgroup v2 controller at `/sys/fs/cgroup` four times a second and writes the
limit as MemTotal and, as MemAvailable, the limit minus the usage plus what the
kernel frees before it kills in the cgroup: the file cache no process has
mapped, on both the inactive and the active list, and the reclaimable slab. The
VM-side publishers count the file cache on both lists, mapped or not, and the
slab, and hold back a fixed reserve instead, since under gVisor the mapped
figure is mostly the sandbox's own memory. The local program removes the
file while the container is uncapped (and keeps checking, since `mngr docker
resize` can cap a running container), and touches nothing where it has no
answer: no cgroup v2 memory controller (lima's root cgroup, gVisor's own
cgroupfs) or a counter it cannot read, so the gen-2 VM's file is never
disturbed and earlyoom otherwise logs once and uses `/proc/meminfo` alone.
Under gVisor it exits at once, since the VM publishes the file. earlyoom's swap gate is
held open (`-s 100,100`): under runc the container sees the host's swap as its
own, which would otherwise keep earlyoom from ever acting on a laptop with swap.
A docker workspace can in fact swap: its `memory.swap.max` is docker's default,
equal to its memory cap, and a workspace pushed past its memory cap spills into
swap rather than being OOM-killed. So the publisher also writes the cgroup's own
swap, as `SwapTotal` (`memory.swap.max`, never more than the host's swap, and
the host's when the cap reads `max`) and `SwapFree` (that less
`memory.swap.current`, never more than the host has free). A cgroup with no
swap accounting is published without them. The pinned earlyoom ignores the two
lines; a release that reads them (imbue-ai/earlyoom, swap-aware
`--host-meminfo`) lets the swap gate take a real threshold.

- **`bands`** -- the `oom_score_adj` value per band and the helper that writes
  it. From least- to most-expendable: never-kill infrastructure (0) < built-in
  services and apps (`SERVICE_BANDS`, 5-75, keyed by service name and by the
  `priority` an app's manifest declares; the chat app sits at 25, just above
  the agent observer at 24, itself just above the shell) <
  user-created services (`USER_SERVICE`, 200) < user agent (300) < worker agent
  (600) < the Screen's stack (`SCREEN_STACK`, 850: the desktop an agent or the user
  launched, so it goes before a worker or a fresh chat and after the programs on
  it) < agent
  subprocess (900) < Chromium's own processes (910-960, renderers at the ceiling). Chat agents occupy a *dynamic* range that straddles the worker
  band and, for a chat left long enough, every band above it:
  `CHAT_AGENT_FLOOR` (300, a chat being engaged with right now) through
  `CHAT_AGENT_BASE` (560, idle but recently used, and the launch band)
  up to the aged stage (1000, left long enough to count as abandoned, above
  Chromium's renderers).
  The chat app's prioritizer moves a chat within that range from live
  engagement and elapsed idle time (see "Dynamic chat band" below).
  An idle recurring chat (a chat a workspace program, such as a routine, keeps
  under a key, and whose status is `idle`) is placed at `IDLE_RECURRING_CHAT`
  (1000), tied with an aged chat, whatever its engagement. The workspace's own
  programs start a recurring chat, never a user directly, so an open window or a
  recent message is no sign that anyone is waiting on it, and a shed costs it
  only a cold start at its next message.
  Bands are positive-only: a negative value (true "never kill")
  needs `CAP_SYS_RESOURCE`, which the container does not have, so the never-kill
  infrastructure (sshd, supervisord, earlyoom, earlyoom-stamp, tini, tmux)
  simply keeps the inherited default of 0 and is additionally shielded by
  earlyoom `--avoid`. The service order is a best-effort steer, not a hard
  guarantee -- see "Protection is soft" below.
- **`cgroup_meminfo`** -- the container's own memory headroom, read from its
  cgroup, in the form earlyoom's `--host-meminfo` takes; the
  `publish_cgroup_meminfo` program writes it under runc.
- **`app_registry`** -- the narrow, stdlib-only reader of the app registry the
  backstop listener uses: each registered app's `priority` band name, by the
  supervisord program that runs it. It also holds `is_stoppable_app`, the one
  rule for which apps the workspace may stop to free memory, which the memory
  command, `stopping` and the System Monitor's Quit share.
- **`agent_identity`** -- classifies an agent from its label (primary, chat, or
  worker), used by the launch wrapper to pick the band. An agent whose record
  can't be read matches none of these and is tagged least-protected (worker band).
- **`registry`** -- one file per agent process recording its pid, start time and
  boot id, so a killed pid can be mapped back to "which agent" (earlyoom's
  after-kill hook is handed only a pid that is already gone), and so the chat
  app's prioritizer can re-tag an agent's processes by its id. A reader counts an
  entry only while its pid is still that process, started at the recorded time in
  the same boot: pids are reused within hours under gVisor, `/proc/<id>` also
  resolves for another process's thread, and the registry outlives a container
  restart while start times count from boot. An entry written before start times
  were recorded counts while its pid is a process whose environment carries the
  agent id the entry names. The kill hook, which reads an entry after its process
  is gone, can check only that it was recorded in this boot.
- **`ledger`** -- the append-only shed ledger and the revival-notice bookkeeping.

Tagging happens at three startup points, each setting a process's band directly
without inspecting the process tree:

| What | When | Band | Set by |
|---|---|---|---|
| never-kill infra (sshd, supervisord, earlyoom, earlyoom-stamp, tini, tmux) | (inherited) | protected (0) | nothing -- 0 is the default, plus earlyoom `--avoid` |
| a built-in supervisord service or app | launch | its `SERVICE_BANDS` value (an app's is the `priority` its manifest declares) | `system/services/oom_priority/bin/oom_tag_service.py <service>` (command prefix) |
| a user-created supervisord service or app | launch | user service (above every built-in) | `system/services/oom_priority/bin/oom_tag_service.py user` (command prefix) |
| a workspace terminal's shell (a `terminal-N` tmux session's pane, and everything run in it) | session creation | `terminal-session` (the user-service level, 200) | `system/services/oom_priority/bin/oom_tag_service.py terminal-session bash -l`, the session command the terminal app gives `tmux new-session` (a pane otherwise inherits the tmux server's protected 0) |
| an agent's main process | launch | chat -> the idle-but-fresh chat band (560); worker or unidentifiable -> worker agent | `system/services/oom_priority/bin/agent_oom_launch.py` |
| an agent's subprocesses | each Bash tool call | agent subprocess (most expendable) | `system/scripts/agent_rewrite_bash_command.py` (PreToolUse; also sets the commit identity) |
| a command an agent waits on through `run_in_background.py --waiter` (a lead's wait on its worker) | launch | user service (200), with the runner that reports it; a shed one is started again while its agent runs | `system/scripts/workspace_bare_scripts/run_in_background.py` |
| the Screen service | launch | `screen` (72, an ordinary service band; Files and Getting Started sit above it) | `system/services/oom_priority/bin/oom_tag_service.py screen` (command prefix) |
| the four programs of the Screen's stack (`screen-xorg`, `screen-session`, `screen-pulse`, `screen-neko`) and its watcher | launch | `SCREEN_STACK` (850), by program name through `_NON_SERVICE_PROGRAM_BANDS` | `system/services/oom_priority/bin/oom_tag_service.py <program name>` (command prefix) |
| a program started on the Screen by `screen run` | launch | agent subprocess (900) | the Screen service's launcher (`oom_tag_shell_prefix`) |
| a program started from the Screen itself (the XFCE menu, a terminal on it) | the Screen service's sweep, every 10 s | agent subprocess (900) | the Screen service's band sweep (`screen.band_sweep`) -- see "The Chromium exception" below |
| Chromium's own processes | the same sweep, with a burst after a launch or a new tab; any other Chromium (an agent's, a test's) within the resource sampler's next round, every 5 s | `[SHARED_BROWSER_FLOOR, SHARED_BROWSER]` (910-960), renderers at the ceiling | the Screen service's band sweep, and `bands.raise_chromium_into_browser_band` from `resource_sampler` -- see "The Chromium exception" below |

Each supervisord service tags itself the same way an agent's main process does:
its `command` in `system/supervisord.conf.d/<name>.conf` runs `system/services/oom_priority/bin/oom_tag_service.py <key> <the
real command>`, which sets its own `oom_score_adj` from `SERVICE_BANDS` and then
`exec`s the command in place (the band survives `execve` and is inherited by
every child). Built-in services pass their own name; a **user-created** service
(added via the `update-app` skill) passes the `user` key so it is shed before
any built-in service. An unknown key is tagged as `user` too (with a warning):
an unrecognized service must fail *expendable*, never protected.

The same wrapper is where a program waits on the boot of a workspace's creation.
Whoever created the workspace is waiting for its first page, which the share
gateway, the shell and the chat app serve, and every other program starting
beside those three takes the cores they start on. So the boot that finds the
creator's initial data marks a hold (`/run/first-page-hold`, written by the
bootstrap), and the wrapper, once it has tagged itself, keeps a program whose key
is not one of those three back until the shell and the chat app accept
connections and ten more seconds have passed (`oom_priority.first_page_hold`).
A program that finds them accepting already starts at once, so only the boot's
own start is held, and a mark holds nothing once it is a minute old. supervisord
reports a waiting program as running. `env-converge`, which starts through no
wrapper, waits in its own line
(`system/services/oom_priority/bin/wait_out_first_page_hold.py`). On every other
boot there is no mark and nothing waits.

A **backstop event listener** (`system/services/oom_priority/bin/oom_tag_backstop.py`, the
`oom-tag-backstop` supervisord program) covers the one case the prefix cannot: a
service whose command omits the wrapper entirely, which would otherwise keep the
inherited `oom_score_adj` of 0 and sit as protected as sshd/supervisord. On
every `PROCESS_STATE_RUNNING` event (boot and each restart) it resolves the
program's expected band (`bands.supervisord_program_band`) and raises the
process -- plus any children it already spawned, found via a
`/proc/<pid>/task/*/children` walk -- up to that band. The resolution reads
the app registry first: an app's manifest (`system/apps/<package>/app.toml`)
declares a `priority`, which `forward_port.py` copies onto the app's
`data/.state/apps.toml` row together with its `program`, and the listener
re-reads the registry (`oom_priority.app_registry`, stdlib-only) on every
event and maps the program to that row's `priority`, a `SERVICE_BANDS` key
(`user`, the default every scaffolded app declares, is `USER_SERVICE`; so is
a band name that does not exist). A program with no row -- the services that
never register, such as `share-gateway` or `cron` -- resolves by *program
name*: a built-in's own `SERVICE_BANDS` key, or `_NON_SERVICE_PROGRAM_BANDS`
for the infrastructure and the one-shots, and `USER_SERVICE` for anything
unrecognized. The `oom_tag_service.py <key>` prefix passes band keys by name.
It only ever raises,
never lowers, so a process already tagged higher (a Chromium process the
browser sweep has remapped into its band) and the `PROTECTED` programs
(earlyoom, the listener itself, publish_cgroup_meminfo, and the one-shot
env-converge) are never demoted. Because this path *raises*, a built-in
missing from either band map is not merely left alone but actively pushed to
`USER_SERVICE`, above every other built-in -- so
`oom_tag_service_test.test_every_built_in_supervisord_program_has_an_explicit_band`
requires every program the config declares -- the main file and every drop-in
under `system/supervisord.conf.d/` alike -- to name its band outright, unless it
declares itself user-created by passing the `user` key (for those the
fallback is the intended band, and the two mechanisms agree on it), and
`system/test_app_manifests.py` requires every built-in app manifest's
`priority` to be a `SERVICE_BANDS` key other than `user`. The
prefix remains the primary mechanism because it tags at spawn:
the RUNNING event fires only after `startsecs` (~1s), leaving a short window
where an unwrapped service runs untagged.

The agent's main process tags *itself*: the `claude` and `worker` agent types'
`command` (in `.mngr/settings.toml`) runs `system/services/oom_priority/bin/agent_oom_launch.py`, which
sets its own `oom_score_adj` to the agent band, records its pid, then `exec`s
claude in place. (Both the `claude` and `worker` types set the command. The
`worker` type has to repeat it rather than inherit it from `claude` because of an
mngr config-load bug: `load_config` ends with a `MngrConfig.model_validate` that
re-marks every agent-type field as explicitly set, so `resolve_agent_type`'s
`parent_type` inheritance treats a child's defaulted `command` as set and clobbers
the parent's value. The config resolver inherits correctly in isolation -- only
the full load path breaks it -- so a worker without this line launches plain
claude and never gets its band. Setting it on both types is the reliable fix.)
Because the band and pid survive `execve`, the tagged process *is* the claude
process, so its band is set before any subprocess exists. A subprocess inherits its
agent's band by default; the PreToolUse hook raises it the rest of the way so a
runaway build/test/browser is always shed first.

npm-installed codex needs one exception. Its `codex` command is the npm entry point
(`bin/codex.js`), which runs the native binary as a child rather than exec'ing it,
so exec'ing `codex` would leave the registered pid on `node` while earlyoom sheds an
unregistered child. For `codex` the wrapper therefore execs the native binary
directly, picking it for this machine's platform exactly as the entry point does,
with the environment the entry point would set. `system/scripts/setup_system.sh`
fails the build if a codex version bump moves that binary, and the wrapper warns on
stderr if it finds the npm entry point without it before falling back to the entry
point.

agy bound to an account that holds a Gemini API key is the other exception. agy
reads no key file: it runs on a key only when `GEMINI_API_KEY` is exported and its
`modelProvider` setting is `gemini`. So for `agy` the wrapper follows the agent
home's link to its account's OAuth token back to the account folder and, when that
folder holds a `gemini_api_key` and no Google sign-in (which outranks the key), execs
agy with the key in `GEMINI_API_KEY` and `"modelProvider":"gemini"` in its settings.
A folder that also holds a `gemini_base_url` names the endpoint its key goes to in
place of Google's API, and agy gets it in `GOOGLE_GEMINI_BASE_URL`.
agy uses only the last `--settings` it is given, so the wrapper merges the setting
into the last one among mngr's arguments, or puts `--settings
{"modelProvider":"gemini"}` ahead of them when they carry none. It is still one exec
of agy, so the registered pid stays the one earlyoom kills. The account is read at
every launch, so a changed key takes effect when the agent restarts.

## The Chromium exception

Everything above rests on inheritance: tag a process once and its whole subtree
keeps the band. Chromium is the one process in the workspace that breaks this.
Each Chromium process overwrites any inherited `oom_score_adj` once at its own
startup with Chrome's internal gradation (browser/zygote 0, gpu/utility 200,
renderers 300 -- `AdjustLinuxOOMScore` in chromium's `chrome_main_delegate.cc`,
with no flag to disable it). Left alone the memory-heavy renderers would end up
at 300 -- *more* protected than workers (600) and agent subprocesses (900),
inverting the design.

The kernel cannot forbid the lowering: without `CAP_SYS_RESOURCE` any process
may lower its own value back down to its inherited floor (`oom_score_adj_min`,
0 everywhere in this container). But Chromium writes each value exactly once
(its continuous re-adjustment is ChromeOS-only), so an external raise sticks.
The Screen service (`system/apps/screen`, which launches the browser's Chromium
and runs the desktop it shows on) therefore sweeps the process trees of the
Chromium it launched and of its `screen-session` program and remaps every
Chromium value found below `SHARED_BROWSER_FLOOR` (910) into
`[SHARED_BROWSER_FLOOR, SHARED_BROWSER]` via `bands.shared_browser_oom_score_adj`.
The mapping is order-preserving, so Chrome's gradation decides where in the band
each process lands -- which is what makes earlyoom shed one tab's renderer
before the whole browser. The sweep only remaps values below the floor, so it is
idempotent. The same sweep is what raises everything else started from the Screen
(the XFCE menu, a terminal on it), which inherits the session's band, to
`AGENT_SUBPROCESS`, leaving only the session's own programs (`xfce4-session`,
`xfwm4`, `xfce4-panel`, `xfdesktop`, `xfsettingsd`, `xfconfd`, the D-Bus daemon)
in the stack's band (`SCREEN_STACK`, 850); under pressure the order is Chromium's
renderers, then the programs on the Screen, then the stack, then the agents (the
Screen spec, section 9.4), with a chat left for hours climbing past each in turn
(see "Dynamic chat band" below).

The input range is Chrome's own gradation (0-300), **not** 0-1000. Scaling
against 1000 would compress every Chromium process into 910-925, the bottom
third of the band, and leave the top to whatever merely *inherited* a high value
-- which is never a renderer, since a renderer always self-writes. That is
exactly backwards: the renderers hold nearly all of a browser's memory and cost
one tab to shed, so they belong at the ceiling.

The same reasoning is why the **Screen service is not in this band at all**. It
launches Chromium and is tagged as an ordinary service (`screen`, 72). Shedding
it frees almost nothing: it holds little memory, and supervisord restarts it
straight back. Sitting at the ceiling it would be picked first under every
memory-pressure episode while releasing none of the memory that mattered.
Crashpad is never remapped at all: it re-parents to init, so the sweep (which
walks the launched Chromium's and the session's descendants) never sees it, and
it just keeps the band it inherited at fork time.

The sweep runs every 10 seconds and in a burst after each event that spawns
Chromium processes (a launch, a new tab opened by the launch path, the open:url
handler or a restore), about one sweep a second for six seconds, because the
processes spawn and self-write their values over the seconds *after* the event.

A Chromium the Screen did not launch is no descendant of anything it sweeps: the
browser an agent drives with Playwright, or a test's (an update worker's
screenshot or browser suite). Left at Chrome's own gradation, its renderers sit
at 300, more protected than every idle chat, so earlyoom sheds a chat to make
room for a test's browser. The resource sampler's walk already names every
process each round (`/proc/<pid>/stat`), so it hands those names to
`bands.raise_chromium_into_browser_band`, which remaps every Chromium below the
floor the same way, whoever launched it. It is raise-only like the sweep, and a
browser waits at most one round (5 s) to be banded.

## Dynamic chat band

Every agent's band is set once at launch and never changes -- with one exception:
**chat agents**. A chat is a user-facing agent (`user_created` label), and how
expendable it should be depends on how engaged the user is with it, which is only
known at runtime. So the launch wrapper tags a chat at `CHAT_AGENT_BASE` (560),
and the chat app's `ChatOomPrioritizer` moves it in both directions from
there: down toward `CHAT_AGENT_FLOOR` (300) as the user engages with it, and up
to the aged stage (1000) as it is left alone.

Two forces, combined through a single **freshness** factor that decays with idle
time (1.0 for the first hour, reaching 0.0 at the aged stage, eight hours in --
the schedule is the `CHAT_STAGES` table in `bands`):

- **engagement** lowers the score: an open tab, a visible tab, and how recently
  the chat was messaged relative to its peers. Each bonus is scaled by freshness.
- **staleness** raises it: `(1 - freshness)` of the distance from
  `CHAT_AGENT_BASE` up to the aged stage's band.

Because the same factor scales both, engagement *delays* the climb but never
blocks it: a chat with a visible tab that has gone untouched for that long still
ends at the top. That is deliberate. Shedding an idle chat costs almost
nothing -- its transcript stays on disk and readable, and the next message
transparently revives it (mngr restarts a `STOPPED`/`DONE` agent before
delivering), so the only cost is a slower next message. Shedding a running worker
destroys in-flight work. So a chat nobody has touched in hours is genuinely worth
less than the worker a live chat just spawned.

The climb does not stop at the worker band. On the way to the aged stage a chat
passes the Screen's stack, then an agent's subprocesses, then all of Chromium,
whose renderers stop short of the top of the scale so that of an aged chat and a
tab holding the same memory the chat goes first. It is the same argument taken
further. A shed renderer takes the page an agent or the user was on, and a shed
subprocess takes work an agent in use is waiting for, while the chat still costs
one slow message. The main chat climbs like any other. The chat app starts it
again as soon as it is shed, and a process that has just started counts as
fresh.

The exception is a chat that is **mid-turn** (a running lifecycle state): it is
doing work right now that a shed would destroy rather than defer, so its
staleness climb is suspended for the duration of the turn and it stays below the
worker band. Both edges of the turn count as engagement, so a chat that ran for
three days starts aging from when its turn *ended*, not when it began. A chat
whose turn has ended to wait on one of its harness's own background tasks (one
of Claude's, say) counts as mid-turn too, since a shed would end that task
unreported. One waiting only on `run_in_background.py` commands does not: the
runner outlives a shed, and its report revives the chat.

Idle time is measured from the most recent of: a message sent through the UI, a
key or pointer press in its page, either edge of a turn, or -- as a floor -- its own
`claude_process_started` mtime, so a freshly revived chat is never stale. A chat
with no evidence at all counts as fresh: it is demoted only on positive evidence
of abandonment. A page merely being shown never counts: a page shows again with
nobody there (a heartbeat returning after its report expired on a sleeping laptop,
a reload, a desktop switch). The lifecycle signal is what covers a chat messaged
*outside* the UI (by `mngr message` or another agent), which the frontend never
reports.

Re-tagging is event-driven plus a slow sweep (`SWEEP_INTERVAL_SECONDS`, 60s), and
every pass runs on the prioritizer's one background thread. The events -- a presence
report (`POST /api/chats/<chat_id>/presence`) that changes whether any page has the
chat open or showing or carries input (a heartbeat that does none of these asks for
nothing), each message sent through the chat app, and each lifecycle change from the
observe stream -- cover everything that changes a chat's engagement. Each only asks that
thread for a pass, so no request waits on one; passes run one at a time, at most one
every `MIN_PASS_INTERVAL_SECONDS` (2s), and each reads the pid registry once for
every chat (`live_pids_by_agent_id`) and `/proc` once per registered process. The
sweep exists because two inputs change with nothing to announce them: a chat crosses
a ramp threshold by sitting still, and a page that vanished without its closing
report stops counting only when its report expires. The revive-on-message path is
race-free, because the send blocks until the revived process is ready -- the wrapper
registers its pid before `exec`, so the pid exists by the time the frontend reports
activity after the send returns.

Across a system-interface restart the per-chat message times are re-seeded from
the durable client-activity log; without that, every chat would look
never-messaged and start aging from its process-start time. An agent whose record
can't be classified as a chat at all still falls through to the worker band, not
a protected one.

## Changing the policy

`bands` is laid out as its types, the tables that fill them in, and the functions
that read the tables, so who is shed first changes by editing a table:

| To change | Edit |
|---|---|
| a fixed band (a worker, an agent's subprocess, the Screen's stack) | its constant |
| a service's place among the services | its `SERVICE_BANDS` row |
| how long a chat stays fresh, when it counts as aged, and the band at each | its `CHAT_STAGES` row |
| what an open tab, a visible tab, or a recent message is worth to a chat | `CHAT_ENGAGEMENT` |
| where Chromium's processes land | `BROWSER` |

How long a chat must be left before it counts as aged is the one idle time on
the `aged` row. `chat_agent_oom_score_adj` takes the stage table as an argument,
so a schedule can be tried without editing the module.

When earlyoom acts is not in `bands`: its two thresholds are the `-m` argument in
`system/supervisord.conf.d/earlyoom.conf`.

Whenever the policy changes, run the drill against the change before it lands.
From an mngr checkout:

```bash
just dwt-oom-drill /path/to/this/checkout
```

It builds a throwaway local Docker workspace from the checkout, runs
`bin/oom_drill.py` there (one memory-holding sleeper at each score the policy
assigns, shed by the workspace's own earlyoom), prints the verdict, and removes
the workspace. A changed score fails `bin/oom_drill_test.py` until the drill's
`DEFAULT_BANDS` matches it, and the Imbue Studio smoke journey runs the drill
again in a real workspace before a release reaches production
([OOM_DRILL.md](OOM_DRILL.md)).

## Outputs

- **Shed ledger** (`data/.state/oom_priority/events/shed.jsonl`): append-only,
  written by `system/services/oom_priority/bin/earlyoom_record_shed.py` (earlyoom's `-N` after-kill hook).
  One `process_shed` line per kill, carrying the agent name only when an agent's
  *own* process was shed, plus why earlyoom picked the victim (`oom_score_adj`,
  `badness_kib`, `vm_rss_kib`, and the `ordering`: `kernel_badness`, or
  `upstream_fallback` if earlyoom's startup self-check could not read those
  inputs, which also leaves `badness_kib` null; null when earlyoom did not
  report them). Read by the revival-notice hook
  (`system/services/oom_priority/bin/claude_shed_notice_hook.sh`, which starts
  `claude_shed_notice_hook.py` only when the ledger names the agent) and the
  launch-task report poll. A `memory_stop` line records a chat or worker a
  `workspace_memory.py stop` (or a System Monitor Stop) killed to free memory,
  a `memory_stop_cleaned` line the `cleanup` that finished it, and an
  `ended_agent_stopped` line a chat or worker whose process ended by itself that
  `cleanup` stopped. The revival-notice hook tells an agent of a `memory_stop`
  that carries `notice_owed` on its next start: it was stopped on purpose, it
  did not crash. A line from before the hook told of memory stops has none. The
  chat app can keep listing a stopped agent `DONE` for minutes, so these lines,
  not the listing, say that `cleanup` already stopped it.
- **Processes left behind** (`oom_priority.leftovers`, read by the Caretaker's
  nightly check): a process whose parent is pid 1 that is neither one of the
  container's own nor a running agent's, and a zombie its parent never
  collected. A `run_in_background.py` runner counts as its chat's while the chat
  app lists the chat in any state, since it may still be delivering its report.
  Nothing here stops either: the Caretaker reports them and asks.
- **Agent-pid registry** (`data/.state/oom_priority/agent_pids/<pid>.json`): written
  by the launch wrapper (`system/services/oom_priority/bin/agent_oom_launch.py`), read by the kill hook,
  the chat app's prioritizer, System Monitor, the resource sampler and the workspace memory command.

Both live under `runtime/` so they ride the runtime-backup branch. Their absolute
location is pinned via `OOM_PRIORITY_RUNTIME_DIR` (see `.mngr/settings.toml`) so
the container-level kill hook and every agent's per-worktree hooks resolve the
same files. `paths` is the single source of truth for the layout, and -- like
every module here -- is stdlib-only, so the hooks (which run under a plain
`python3`, not `uv`) can import it via a `sys.path` insert.

## Workspace memory

`system/services/oom_priority/bin/workspace_memory.py` says what holds the
workspace's memory, measured the way the memory guard measures it, and what
could be stopped to free some, and stops one of those when asked (the
`free-workspace-memory` skill is the flow around it). Only `stop` and `cleanup`
change anything, and nothing re-tags a process.

```bash
python3 system/services/oom_priority/bin/workspace_memory.py free               # only the free memory line
python3 system/services/oom_priority/bin/workspace_memory.py list --stoppable   # only what could be stopped
python3 system/services/oom_priority/bin/workspace_memory.py list               # everything holding memory
python3 system/services/oom_priority/bin/workspace_memory.py list --json        # the whole report as JSON
python3 system/services/oom_priority/bin/workspace_memory.py show <pid or name> # one process, or one row's processes
python3 system/services/oom_priority/bin/workspace_memory.py guard-order        # the order the guard stops processes in
python3 system/services/oom_priority/bin/workspace_memory.py stop <KIND> <NAME> # stop one row the list offers
python3 system/services/oom_priority/bin/workspace_memory.py stop --force <KIND> <NAME> # stop one that is in use
python3 system/services/oom_priority/bin/workspace_memory.py cleanup            # finish the chat and worker stops
```

`free` reads nothing but the meminfo files and earlyoom's program file (for its
threshold), so it is cheap enough to poll while memory is short, when the full
report's service calls would add to the pressure.

Which processes are a chat's, an app's, a service's or a browser's is
`oom_priority.processes`' answer, the one the System Monitor app's breakdown
uses, so a row here and an item there are the same processes with the same
figure. A process belongs to the nearest of its ancestors that is an agent's
main process (every live pid the agent-pid registry holds for it, and failing
those claude found by its command line), the detached runner of a command the
agent started with `run_in_background.py` (its `--agent-id`, read by
`oom_priority.background_runners`: the runner sits under pid 1, outside the
agent's tree), a program supervisord runs, or a browser on the Screen (the
Chromium profile on its command line). The Screen's
stack (`bands.SCREEN_STACK_PROGRAMS`) belongs to the Screen's service, since
quitting the Screen ends it. Under an agent, a language server it started, and a
test run or one-off code check it started (`pytest`, `pyright`, `mypy`, `ruff`,
`ty`, each with everything under it, so a run's own workers count with it), are
rows of their own: `processes.place` gives each process its owner and that role.

What may be stopped, what only when forced, and what never is
`oom_priority.stopping`'s rule, from the facts each owner reports through
`oom_priority.owners`: the chat app's `GET /api/agents?tracked=true` for every
agent (what it is, whether it is busy or archived, whether it is the main chat's, and when
its chat was last engaged with) and the Screen's `GET /api/state` for who drives
it. This command decides nothing about an agent from mngr or the chats' files
itself, and the System Monitor's Stop buttons apply the same rule.

`list` prints:

- **Free memory**, read where the memory guard reads it (`oom_priority.meminfo`
  and "How it fits together" above): the `--host-meminfo` headroom file while it
  is fresh, else `/proc/meminfo`. It takes `MemAvailable`, or `MemFree` when
  there is no `MemAvailable`, and the output names both the file and the field.
  The distinction is not cosmetic: under a memory cap the container's own
  `/proc/meminfo` describes the whole machine or misses what the runtime is
  charged, so it can read several gigabytes more free than the figure earlyoom
  acts on. A reader who takes `/proc/meminfo` for the guard's own figure
  concludes there is room and reruns a command the guard goes on shedding.
  The line also gives the room left before the guard acts: the free memory
  above the share of `MemTotal` that earlyoom's program line passes as `-m`
  (`system/supervisord.conf.d/earlyoom.conf`), since the guard starts stopping
  processes there, not at zero.
- **What the guard stopped in the last hour**, from the shed ledger's
  `process_shed` lines: an agent by name, anything else by its program, with how
  many times each, and how long ago the last was (`recent_sheds` in JSON).
- **Chats and workers**, from the chat app's listing, each whose processes run
  here, with when its chat was last engaged with (the clock the chat's memory
  band ages on: a message, a key or pointer press in its page, a turn starting
  or ending, or its process starting). How recently is shown so the oldest can
  be offered first; it never keeps a chat off the list. One the chat app reports
  busy (a turn in flight, or a background task that will start its next one) is
  listed under CAN STOP as `with --force`, since stopping it interrupts that
  work. The main chat, the services agent and a room's reader are never
  candidates: the chat app starts the main chat again as soon as it stops. Its
  memory is the summed anonymous memory of its processes (see below), less its
  language servers and test runs.
- **A chat's code helpers (its language servers), and its test runs and code checks**, as rows of
  KIND `code-helpers` and `checks`, NAMEd by the chat. Code helpers are
  started again when the agent needs them, so they stop as asked; a test run or
  check stopped fails, and the agent sees it fail, so it stops only `with --force`.
- **Apps the workspace may stop**, from the shell's `GET /api/inventory` joined
  to the programs supervisord reports running. A candidate has a program, is not
  critical (the shell, the chat and the terminal are what the workspace is
  reached and talked to through), does not share a critical app's program (the
  stop would take that app down with it), and is not internal:
  `app_registry.is_stoppable_app`, the rule `stop` and the System Monitor's Quit
  apply too. It is listed only while its program is running. The Screen is one:
  its row holds its service and its stack, not the browser, which is its own row,
  and says that quitting it ends the browser and every program on the Screen.
  While an agent drives the Screen it is `with --force`. Each row carries how many windows show the app
  (`window_count` in JSON), which is what decides whether stopping it takes
  something off the user's screen: an app a window shows reads `on screen`
  rather than `yes` under CAN STOP, and `list --stoppable` prints those in a
  second group, to be offered only when the first is not enough. Each row also
  says whether the shell stops the app by itself once no window has shown it for
  the grace period (`stop_when_no_windows` in JSON). An app it does not is one
  that may do work between requests, so it is the costlier one to take down.
- **The browser**, from the Screen service's `GET /browsers`
  (`system/apps/screen/README.md`, "The browser"): every `running` browser, `on
  screen` while a window of the `screen` app exists on any desktop (the same
  inventory document), and `with --force` while an agent drives the Screen.
- **Everything else holding memory, with why it cannot be stopped**: the main
  chat, the services agent, a room's reader, an agent the chat app reports
  `STOPPED` or `DONE` whose processes still run, one the chat app does not list,
  every running program that is not a candidate's (a critical or internal app,
  a workspace service no app names, one row per program), and the processes
  nothing above started, under "SSH access", "Internal system" or "Other" by
  their command. Each row says why it is not a candidate and carries
  the same memory figure, so "what is using the memory" is answered by the
  same numbers as "what can I stop". In JSON each section carries these as
  `others`, and the last as `unowned`.
- **What no process holds**, so the list adds up to the memory in use: the
  shared memory segments programs map, counted once (Shared), the files in
  `/tmp` where it is a tmpfs (Temporary files), and the rest (System: the
  kernel, and the processes that cannot be read). `totals` in JSON.

`show <pid>` prints one process's own memory, its band, and the row it belongs
to; `show <name>` prints one row (by its NAME or TITLE) with each of its
processes, and for a chat its code helpers' and test runs' rows too. This is how to answer "how much is this using" for anything.

`guard-order` prints the processes in the order earlyoom would stop them,
highest score first, scored as the fork does ("How it fits together" above):
each process's memory (its anonymous memory under gVisor, its resident size on
a Linux kernel) plus its swap and page tables, plus its `oom_score_adj` times a
thousandth of `/proc/meminfo`'s `MemTotal` and `SwapTotal`, less 300 band points
for a name `--avoid` shields. The guard stops one process at a time, so the
order is of processes, not of chats or apps.

The Screen's stack never stops for emptiness and the browser is never stopped
when its windows close, so a browser nobody is looking at keeps its memory until
it is stopped; closing the Screen's window frees nothing on its own.

Each figure sums the processes' anonymous memory (the `Anonymous` lines of
`smaps_rollup`, or of `smaps` under gVisor, which has no rollup); under gVisor
that is also the memory earlyoom scores by. It leaves out the binaries and
libraries every process maps, which resident size counts in each of them: under
gVisor an agent harness's `VmRSS` reads up to ten times its anonymous memory.
Pages a process still shares with its parent after a fork count in both, so a
browser can read somewhat above what stopping it frees; read the free memory
again after stopping something.

Each source is read on its own. When the chat app, the Screen service, the
shell or supervisord cannot be read, that section says so, and its candidates are
`null` in JSON: "unknown", not "none". What its processes hold is still listed,
with CAN STOP reading `unknown`. When who drives the Screen cannot be read, the
Screen and its browser are `with --force`, since nothing says no agent is using
them. The other sections are still listed, and
the command still exits 0. The shell is read once, and its one document answers
both the apps and whether a window shows the Screen, so a shell that cannot be
reached takes both sections to "unknown" together.

A lead runs `list --stoppable` when one of its agents reports a shed. It shows the
user the list and the free memory, and stops only what the user approves (an
update is the one flow that stops some of them on its own judgment, without
asking, and a scheduled update goes furthest; see the `update-self` skill). The
listing's three groups are the order to offer them in: what interrupts nothing
and takes nothing off the screen, then the apps and browser a window shows,
then what is in use. Within each, chats and workers come first, unused the
longest first, then the rest largest first. After the groups, `list --stoppable`
names the three largest rows it cannot offer, so an agent asked what is using
the memory as well as what could be stopped does not answer from the stoppable
rows alone. A stop of a chat, worker or browser its owner lists that runs
nothing here is refused with its state (`not running (STOPPED)`), not as a name
nothing has.

`stop <KIND> <NAME>` stops one row, named exactly by its NAME, TITLE or an alias,
and only a row `list` offers (`yes`, `on screen` or `with --force`); any other
is refused with the reason `list` gives. It goes through `oom_priority.stopping`,
which the System Monitor app's Stop buttons use too, and which asks the owner's
facts again when it runs: something in use is refused unless `--force` is given
(the System Monitor asks the user a second time, with what it would interrupt),
and the main chat, the services agent and a room's reader are refused even then.
Each kind is stopped the one way the rest of the workspace expects.

A chat or a worker is stopped in two parts. Its owner's own stop costs memory:
the chat app's runs `mngr stop` and `mngr observe` (about 200 MiB), a worker's
archive runs `uv`, Python, `mngr list` and `mngr stop` (about 230 MiB). Measured
on a gVisor workspace with about 50 MiB left before the guard's line, a worker's
archive pushed it over and the guard stopped seven other processes, the Screen's
display among them. So `stop` ends the agent's processes at once (SIGKILL to its
main processes from the agent-pid registry, and everything under them, then the
process group of each command the chat started with `run_in_background.py`,
by any of its agents), which frees their memory and costs almost none, and
writes a `memory_stop` line to the shed ledger. Left running, a runner would
report its command's end, and the chat app would start the stopped chat to take
it. Its marker stays, so on the chat's next message the chat app tells it which
of its background commands will never report. `cleanup` finishes each one
later, one at a time, once the stops have freed memory: the
`free-workspace-memory` skill runs it after the stops the user approved, and the
Caretaker's nightly check runs it too.

- **A chat**: killed, then the chat app's `POST /api/chats/<chat id>/stop`, the
  reversible `mngr stop` the chat's own stop runs, which also ends its terminal
  and the activity loop waiting on it. The chat app refuses the workspace's
  services agent and a chat mid-change. The chat restarts on its next message,
  killed or stopped: mngr's send starts a `STOPPED` or `DONE` agent before it
  delivers (`send_message_to_agents` with `is_start_desired=True`, which the chat
  app passes from `MngrMessenger.send_to_agent` in
  `system/apps/chat/imbue/chat/agent_discovery.py`), and for codex, which
  reports "not ready" rather than stopped, `_revive_and_retry_send` in
  `system/apps/chat/imbue/chat/server.py` starts the agent and retries. A chat a
  message started again before `cleanup` runs is left alone.
- **A worker**: killed, then `create_worker.py stop --no-recursive --name <name>`
  (the `launch-task` skill), which archives it, so dead-worker recovery does not
  take it for a crash and restart it, as it would after a plain `mngr stop`.
  Until then its `memory_stop` line says the same to its lead
  (`.agents/shared/references/lead-proxy/dead-worker-recovery.md`). The workers
  under it are rows of their own, stopped only when asked.

`cleanup` also stops, through the chat app, each chat or worker whose process
ended by itself (`DONE`: a crash, or the guard) and that nothing stopped since:
its terminal and activity loop otherwise stay until something stops it. A worker
gets a plain stop there, not an archive, so its lead may still restart it.

The other kinds are stopped at once:

- **A chat's code helpers, or its test runs and code checks**: `SIGTERM` to
  every process of them, found through the owner walk in `oom_priority.processes`.
  The agent starts its code helpers again when it needs them; a stopped test
  run fails.
- **An app**, by its program: the shell's `POST /api/apps/<app>/quit` for every
  app on it, which closes the app's windows and stops the program. Closing them is
  the point: while the program is down the shell parks its port, and any
  connection to it (a page reloading, polling, or reconnecting a socket) wakes
  the app (`system_interface/shell/app_lifecycle.py`), so an app stopped with a
  window open comes back within seconds and frees nothing. Opening the app again
  starts it. Every program carries `autostart=true`, so a restart of the
  services agent (`mngr start --restart system-services`, which every apply
  runs) starts them all again whether or not anything remembered to. Quitting
  the Screen stops its stack through its service first, keeping the browser's
  tabs, then the service; opening the Screen starts it again.
- **A browser**: the Screen service's `POST /browsers/<name>/stop`. This keeps
  the browser's profile and tabs; the browser launch path, `uv run --no-sync
  browser new` or `POST /browsers/<name>/start` starts it again.

Read the free memory again afterwards rather than assuming what a stop freed:
a quit program exits a moment after the shell answers.

## Protection is soft

Two things here are best-effort, not hard guarantees:

- **The never-kill infrastructure isn't truly immortal.** Positive-only bands
  plus `--avoid` keep sshd, supervisord, earlyoom, earlyoom-stamp, tini, and
  tmux very unlikely to be shed, but under sustained pressure with nothing else
  to kill earlyoom will eventually take one. Hard "never kill" protection
  (`oom_score_adj -1000`) needs `CAP_SYS_RESOURCE`, which the container does not
  grant -- a deferred follow-up.
- **The service ordering can be reordered by memory usage.** earlyoom picks the
  highest badness, which adds each process's live memory on top of its
  `oom_score_adj` (one band point is worth MemTotal/1000 of memory). The service
  bands are only ~10 apart, so a service using enough more memory than the one
  below it can outweigh the band gap and be shed first. The bands guarantee the ordering only when memory usage is
  comparable; in the common case the services are lightweight and the order
  holds. Widening the gaps would need to push the top service bands past the
  agent bands, which would defeat the "services outlive agents" goal, so the
  bands stay a steer rather than a strict priority. Under gVisor the memory
  counted is also approximate: anonymous memory is counted in 2 MiB-aligned
  blocks (summed over a workspace, about a fifth of what was counted had never
  been touched), and file pages and
  shared memory are not counted, so Chromium's shared buffers do not add to
  its badness.

## The resource sampler

`bin/resource_sampler.py` (the `resource_sampler` supervisord program) is not
part of the shedding at all: it is the System Monitor app's source for CPU and
the graphs, kept here because it is an always-on, stdlib-only `/proc` reader
like the cgroup publisher, and because it credits a busy stretch's CPU through
the agent-pid registry above. Every 5 s it reads each process's
`/proc/<pid>/stat` once: the change in the sum over every live process of
`utime + stime + cutime + cstime` is the CPU used since the last walk (a
process that exited drops out of the sum while its parent's child counters
grow by its whole lifetime, so nothing is lost or counted twice), which is the
only CPU accounting that exists under gVisor, where `/proc/stat` and the load
average read as zero. It writes under `data/.state/system-monitor/`: the
latest reading with each process's share of capacity and the last 10 minutes
(`recent.json`, replaced by rename every sample and read back on start so a
restart does not cut the graph), a day of minute averages (`history.jsonl`),
and a `cpu_stretch` event (`events/cpu_stretches/events.jsonl`) whenever usage
stayed at or above 90% of the available cores for at least two minutes,
crediting the CPU to the registered agents and supervised programs whose
descendants used it (`resource_sampler.StretchTracker`). The supervised
programs come from supervisord's control socket, through the stdlib-only
`supervisord_client` library (`system/libs/supervisord_client`,
`supervised_pids`), which the sampler puts on `sys.path` beside this package. The memory figure beside each reading is the
guard's own (`meminfo`, the headroom file while it is fresh, else
`/proc/meminfo`). The design is `docs/system/specs/system-monitor.md`.

Memory is credited to the same roots. Every ten minutes the sampler reads each
process's anonymous memory (`processes.read_rollup`, else `processes.read_smaps`
under gVisor: the figure earlyoom weighs there), rolls it up to the chat or program it runs
under, and appends the five largest holders to
`events/memory_holders/events.jsonl`, so a slow leak shows as one holder
climbing across snapshots. A memory stretch opens once the guard's figure has
stayed at or above 85% for a minute and closes once it has stayed below 80%
for a minute (`resource_sampler.MemoryStretchTracker`): it appends a
`memory_stretch_opened` event with the holders at once, since shedding may
take the sampler itself down before the stretch ends, re-reads the holders
every 30 s while memory keeps climbing, and appends a `memory_stretch` event
with the holders at the highest reading when it closes
(`events/memory_stretches/events.jsonl`; both events carry the stretch's id).
