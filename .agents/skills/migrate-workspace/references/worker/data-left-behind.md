# What the data copy leaves behind, and why

`migrate_workspace.py data-excludes` owns the list. Everything on it is
per-workspace identity or the old workspace's own run state. None of it is
user content, and none of it is copied by hand.

**Backups.** `restic.env` is a backup repository keyed by the old workspace's
own random password. With it stay the copies the old workspace kept aside
(`restic.env.<timestamp>`), the credentials of a backup setup it had not
finished (`restic.env.pending`), and the record of that setup
(`data/.state/backup_setup/`). Copying them would point this workspace at the
old one's repository.

**Initial data.** `data/.state/initial_data/` records the initial data the
old workspace was created with. This workspace's boot reads its own copy to
know which parts of its own it has applied.

**The tunnel.** `cloudflare_tunnel.env` is a tunnel minted per `agent_id`.
Copying it would point this workspace at the old one's tunnel.

**The published share.** `share.env`, `share_auth_label`,
`share_gateway_signing_key`, `share_grants.toml` and its lock,
`share_identities.json`, `share_tls/`, and the visiting-agent registry
`agent_access/`. Copying them would have this workspace present the old one's
hostname and certificate, with two machines claiming one share. This
workspace's own share, and who may enter it, is set up from the desktop's
Share panel.

**The old workspace's update runs.** Under `data/.state/update-apply/`:
`run.json`, `schedule.json`, `schedule-origin.json`, `last-dispatch.json`,
`last-start.json`, `installed-version.json`, `release-tags-fetch.json`,
`client-ceiling.json`, `watchdog.json` and `dispatch-attempt.json`. This
workspace arms its own updates from those files, so a copied one would hold
an update back, or start one here that the old workspace had scheduled. The
update settings (`settings.json`) and the version the owner skipped
(`skipped-target.json`) do come over.

**What the old workspace's agents kept of their own runs.**

- The scratch of the update and migration flows (`data/.tasks/update-self/`,
  `data/.tasks/migrate-workspace/`), whose single-flight checks would take it
  for a run in flight here.
- The records of the background commands its chats started
  (`data/.tasks/run-in-background/`).
- Every step record in `data/.tickets/` (`*-step-*`): the progress markers
  private to the chat turn that made them. The owner's regular tickets come
  over.
