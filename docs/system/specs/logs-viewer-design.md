# Logs viewer: design decisions and backend notes

Started 2026-12-02. A working document for the generic system log viewer that would ship with the default workspace template. It holds the decisions made so far, findings and open questions. The full backend research is in [unified-logs-research.md](unified-logs-research.md).

The design was worked out over several rounds of sketches; the prototype app (`system/apps/logs/`) is the current state of it.

---

## Decisions so far

**Audience.** Enterprise users of many shared workspaces who need tight control over who changed what. Not developers.

**Ground rule: the viewer shows logs exactly as written.**
- No rewording of messages, ever.
- No changing severity, ever. If a program labels a line "info", it stays "info".
- No merging several lines into one row.
- If a log says something wrong or unclear, that is a bug in the program that wrote it. The fix goes into that program's log output, not into the viewer.
- "Who did it" is shown only when a record itself names the person or agent (an agent's own conversation record, the author of a saved change, the chat app's record of who sent each message, who-changed-what events). Otherwise it is blank: never inferred, and never repeated from the source.
- Allowed: filtering, hiding (always with a visible note saying what is hidden), searching, charting, and showing times in whatever time zone the reader prefers.

**Layout** (the prototype's current state):
- **One search bar holds everything that narrows the list**, as tokens: a date range, people and agents, apps, "text" searches and ✦ questions. × or Backspace removes one. Typing offers two choices: Enter searches for the exact text (no assistant involved; matches are highlighted in the original lines), and Ask (Cmd+Enter) has an assistant turn the words into a filter, shown as a token with the assistant's plain restatement. A question may ask for things no filter can express. All tokens combine; each narrows the list further.
- **A "Filters" button opens a panel**, always on its top section: When (quick picks, a custom range; dragging on the chart sets the same thing), Who (people, agents, routines), App, and Show. No counts in the panel; the Results count and the chart show the effect of a pick. On/off is shown with check marks.
- **Show** is a checklist of kinds of line: errors and warnings, changes by people and agents (a best guess: the logs record what ran, not whether it changed anything), other things people and agents did, lines with no severity, info, debug, status pings. Its default, "important lines", hides info, debug and status pings. What Show hides is not a token: a quiet line under the bar says how many lines are hidden, with "show all" and "change".
- **Results:** a "Results" title with the total, then a bar chart of what the list shows (problems, changes, everything else; the legend sits under the chart's dates). Dragging across the chart sets the date range and zooms in; drag again to narrow further; "Zoom out" steps back. Hovering over a bar shows its time and counts after half a second. The chart scrolls away with the results.
- **The list:** grouped by day (the date sticks while scrolling, smaller than the Results title). Each row is only the time and the line's text exactly as written, coloured red or amber when the program marked it an error or warning. Clicking a row opens everything else inside it: when (with time zone), source, severity as written, who, type, where it was found, and the original record. A line that looks like it contains a secret is withheld whole, never rewritten, and can't be matched by text search.
- Rejected: a filter sidebar (too noisy), grouping events into stories, lanes per person (too noisy).

---

## The logging standard (for built-in apps and apps people build)

Decided 2026-12-02. Every program in the workspace, whether it ships with the template or is built later, logs the same way. The viewer and the collector never fix logs; they rely on this standard.

1. **Time: UTC, or a time with its own zone offset**, on every line. Details in the next section.
2. **Severity on every line.** Each line says how important it is (debug, info, warning, error, fatal). A line with no severity is a bug in the program that wrote it.
3. **No secrets in logs, ever.** Passwords, tokens, keys and similar must never be written to a log. Scrubbing is the job of the program that writes the log, not of the collector or the viewer. Writing a secret that is kept safely elsewhere (a vault, an environment variable) into a log file that many people can read is the bug itself.

**Found today (2026-12-02 scan).** The Screen app (the built-in remote desktop) writes session access tokens into its log in plain text: every connect and disconnect records a web address containing `?token=...` (8 lines over Dec 1-2, in a log anything in the workspace can read). That breaks rule 3 and needs fixing in the Screen app upstream. A full scan of every log location (program logs, agent transcripts, background command output, agent manager logs) found nothing else real: the other hits were image data inside agent transcripts that happened to look like keys, sample values in source code tests, and public site keys inside saved web pages. A sample-data copy the prototype made had captured the Screen tokens despite collector-side scrubbing (the scrubbing missed one field); it was deleted, which supports doing the scrubbing in the producing program.

How it gets enforced:
- One shared logging setup that the template's programs and newly built apps start from, with UTC times, severity and secret scrubbing built in, so following the standard is the default rather than extra work.
- The guide that agents follow to build apps requires it.
- Programs the template uses but doesn't write (the program supervisor, the web server's request lines, setup tools) are configured to follow it where they can, and listed as exceptions where they can't.

Backstop (decided 2026-12-02, keep it): if a line that looks like a secret still reaches the collector, the viewer withholds that whole line (allowed under the ground rule, because hiding is allowed and the text is never rewritten). It shows "1 line withheld: looks like a secret; the program that wrote it needs fixing" in its place, and the line goes on a list of program bugs to fix.

---

## New finding: every log must use UTC, or say its own time zone

**The problem.** Many programs write times with no time zone, for example `2026-12-02 11:35:10`. That is not one moment: read as Pacific it is 8 hours later than read as UTC. A viewer that merges logs into one timeline has to guess, and a guess is a change to the data, which the ground rule forbids.

**Evidence from this workspace.**
- The program supervisor's own log wrote UTC until the workspace restarted at 11:35am on Dec 2, and Pacific time after it, in the same file, with nothing marking the switch.
- The backup service's log shows `13:36:51` next to a request id stamped `21:36:51Z`: the same moment, two conventions.
- Formats with no zone: the Python logging most apps and services use, every web app's request lines, the program supervisor, and the terminal service. Formats that already carry UTC: the memory guard, and every structured event file (agents, routines, backups, window activity).
- Some lines have no time at all (setup messages, startup banners). They need a time too.

**The rule.** Every log line written in the workspace must carry either a UTC time or a time with its own zone offset (for example `2026-12-02T11:35:10-08:00`). The viewer then only converts for display, which is presentation, not interpretation.

**Where the fix goes.** Almost all affected programs come with the template, so the fix belongs to the template's maintainers, not to one workspace:
- the shared logging setup most Python programs use (one change covers most of them),
- the program supervisor's log setting,
- the web apps' request-line format,
- the convention new apps are built with, so apps people build later follow it too.

Status: not yet reported upstream.

---

## Where the research report conflicts with the decisions

The report below was written before the ground rule. These parts of it need to change:

1. **Inferred severity** (`level_inferred`, deriving a level from a web status code). Conflicts with "never change severity". Replaced by the logging standard: every program writes a severity on every line.
2. **Converting local times to UTC in the indexer** (`ts_quality: converted`). Replaced by the UTC rule above: producers fix their output.
3. **Grouping repeated errors** (`fingerprint`, the `groups` endpoint). Grouping was rejected for the layout; a grouping endpoint should not be built unless that changes.
4. **Redaction at ingest** changes message text. Decided: drop it. Secrets are scrubbed by the program that writes the log (see the logging standard), with at most a withhold-the-line backstop.
5. **Showing only the first line of a message, with color codes stripped.** Probably fine as display, as long as the full original is one click away; confirm.

---

## Open questions

1. **Is the ordinary program log a compliance record**, or only the who-did-what record? It decides where the store lives and how long it is kept.
2. **Several people in one chat.** When several people queue messages into one chat, whose action is the agent's change? The report proposes the author of the turn's first message.
3. **LatchKey.** Ask Imbue's side for a record of credential use, or have the workspace wrap the client?
4. **Report the logging standard upstream now** (UTC, severity, no secrets), or keep it here and send it with the rest later?

---

---

## About the prototype

`system/apps/logs/` is a prototype. It does not read a live store: on first start it builds a frozen sample from the workspace's own records (program logs, agent transcripts, the project history, window activity, routine runs, memory-guard stops, backup events) into `data/.apps/logs/snapshot/`, and serves that. Three made-up teammates (labelled "made up") are added to show a shared workspace. Times without a zone are placed using the workspace's time zone setting, standing in for the UTC logging standard above. Not built yet: the collector, owner-only access in shared workspaces, live updates, and tests beyond the scaffold's.
