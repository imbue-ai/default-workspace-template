# What the data copy leaves behind, and why

`migrate_workspace.py copy-data` owns the list. Everything on it is
per-workspace identity, the old machine's state, or the old workspace's own
run state, and none of it is user content.

**Backups.** `restic.env` is a backup repository keyed by the old workspace's
own random password. With it stay the copies the old workspace kept aside
(`restic.env.<timestamp>`) and the credentials of a backup setup it had not
finished (`restic.env.pending`). Copying them would point this workspace at
the old one's repository.

**The tunnel.** `cloudflare_tunnel.env` is a tunnel minted per `agent_id`.
Copying it would point this workspace at the old one's tunnel.

**The published share.** `share.env`, `share_auth_label`,
`share_gateway_signing_key`, `share_grants.toml` and its lock,
`share_identities.json`, `share_tls/`, and the visiting-agent registry
`agent_access/`. Copying them would have this workspace present the old one's
hostname and certificate, with two machines claiming one share. This
workspace's own share, and who may enter it, is set up from the desktop's
Share panel.

**The old machine's state.** `data/.state/` holds what a program keeps about
its machine and rebuilds here, or must not outlive that machine: the registry
of running apps, the record of the old workspace's backup setup and of the
initial data it was created with, its update runs, its share gateway's files.
This workspace's programs would read a copied one as their own: a copied
update record would hold an update back, or start one here that the old
workspace had scheduled. So none of it comes over except what the user chose
and what their routines have run:

- the time zone (`user_timezone`, `user_timezone_source`);
- the update settings, the version the owner skipped and the update rows
  they dismissed (`update-apply/settings.json`, `skipped-target.json`,
  `dismissals.json`);
- the picture, the tour and the gauge they chose in the shell
  (`system_interface/avatar_selection.json`, `tour.json`,
  `resource_gauge_state.json`);
- each routine's switch, schedule and run history (`routines/`), without its
  locks, and without the run it had in flight or the chat it ran in on the
  old machine;
- the history of the scheduled jobs routines were made from (`jobs/`, which
  `routines migrate-cron` reads);
- what the owner allowed the caretaker to do, with its logs (`caretaker/`).

The lead sorted the old workspace's entries (`state-entries.json`) and
settled each one nobody had sorted with the user (`decisions.md`): the copy
leaves those behind too, and the worker brings the ones the user chose.

The shell's desktop files (`system_interface/`) are among what stays: this
workspace's desktop reads those files live, and they name browsers and chats
that do not exist here, so the lead offers to lay the desktops out again
through the desktop itself, once the branch is merged.

**The undelivered notifications.** `data/system/notification_outbox/` holds the
notifications the old workspace had not yet delivered to its inbox app. They
name the old workspace's chats, which a migration recreates under new ids, and
if the old workspace keeps running its own sender delivers them to its own
inbox, so a carried copy would also appear in this workspace's inbox. This
workspace starts with an empty outbox.

**What the old workspace's agents kept of their own runs.**

- The scratch of the update and migration flows (`data/.tasks/update-self/`,
  `data/.tasks/migrate-workspace/`), whose single-flight checks would take it
  for a run in flight here.
- Its background workers' and harden passes' task files and reports
  (`data/.tasks/launch-task/`, `data/.tasks/harden/`), each naming an agent
  and a branch of the old workspace.
- The worktrees of its careful app edits (`data/.tasks/critical-live/`): a
  git worktree is bound to the repository it was made in.
- The records of the background commands its chats started
  (`data/.tasks/run-in-background/`), and the chat app's markers of the tasks
  each chat waits on (`data/.apps/chat/background_tasks/`), filed by the old
  chats' ids and naming processes of the old machine.
- Every step record in `data/.tickets/` (`*-step-*`): the progress markers
  private to the chat turn that made them. The owner's regular tickets come
  over.

**The chat app's pointers at chats.** `data/.apps/chat/main_chat.json`,
`auto_opened_chats.json`, `last_messaged.json`, `last_replied.json` and
`mentions/` name chats and their agents by id: the main chat, the chats the
app opened on the user's screen, when each was last messaged and replied to,
and each person's unseen mentions in rooms. Every recreated chat gets a new
id, so the old files name nothing here.
