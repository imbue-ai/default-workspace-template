# workspace-backups

What a workspace says of its own backups and does with them, for a client outside it
(the Imbue Studio desktop, or the hosted web client): how the backup runs stand, how
often they run, the list of the backups at its destination, and one backup streamed as
a zip. The `host-backup` service takes the backups, and `workspace_backup_setup` sets
the destination up; this library reads and exports what they leave.

It lives outside `system/services/host_backup` on purpose. The Imbue Studio desktop can
replace that service with the version its own release pins, older or newer than the
rest of the workspace, so this library uses of it only what its README names as stable:
`RESTIC_ENV_PATH`, `parse_restic_env_file` and `run_restic`, the file that names the
service's events directory, the members of an event it reads, `backup_interval_seconds`
in `backup.toml`, and that a changed `backup.toml` starts a backup.

## Modules

- `runs` -- `read_backup_runs` answers how the backup runs stand, from the service's
  event log: `RUNNING` while a backup is in flight, `OUT_OF_STORAGE` when the newest
  one was skipped or refused because the account is over its backup storage, `FAILING`
  when the newest one failed, `NONE_YET` when none has ended and the credentials were
  installed, or the service last started, at most two intervals ago, `UP_TO_DATE` when
  one has succeeded and that success, or the service's last start, is at most two
  intervals old (a workspace that was stopped has missed no backup of the time it was
  stopped for), and `STALE` otherwise; with when a backup last succeeded and last
  failed, and what the newest failure said, with no credential in it. The log is read
  by a reader of this library's own, which skips a line it cannot read and reads only
  the log's end. `ask_for_backup_run` asks the service for a backup now, by moving
  `backup.toml`'s modification time. The system monitor's summary is built on the same
  reader (`scan_recent_backup_ticks`).
- `settings` -- the interval and the verification flag in `data/system/backup.toml`.
  A write edits the one line of its key and keeps every other line of the user's file
  as it is. Saving the file starts a backup, as any change to it does.
- `snapshots` -- `list_backup_snapshots` lists the backups at the destination in use
  with `restic --no-lock snapshots`, newest first; retention keeps a repository to
  about ninety, so the list is the whole of them. `BackupSnapshotLister` keeps the
  last listing until the credentials change, a tick of the service ends, or ten
  minutes pass.
- `export_plan` -- how a backup's tree is cut into batches of bounded size (below).
- `export` -- `backup-export`, the program that writes one backup to its standard
  output as a zip while it builds it.
- `exports` -- `BackupExports`, what the shell reserves and runs exports through: one
  reserved by a request, fetched once within a minute, and one at a time.
- `credentials` -- the variables of the `restic.env` in place, and the striking of
  their values out of words that are shown to a client.

## How a backup is exported

`restic dump` writes one file at a time and fetches each blob with a request of its
own, which costs a round trip to the storage for every small file. A restore fetches
pack by pack and in parallel, which wants a directory to write into. So `backup-export`
restores the backup a batch at a time into scratch space and adds each batch to the
zip:

1. List the backup (`restic ls --json`) into a compact file in the scratch space.
2. Plan the batches in two passes over that file, keeping one total for each directory
   and nothing for each file. A directory whose whole tree is at most a batch
   (256 MiB) is one unit, named to restic by one pattern. A larger directory is split
   into its subdirectories, each planned the same way, and its own entries, each a
   pattern of its own. A file of 64 MiB or more in a directory that is split is set
   aside. A batch holds at most 256 MiB and at most 2,000 patterns.
3. Restore each batch (`restic restore --include ...`), add it to the zip, delete it.
4. Stream each file that was set aside from `restic dump`, which does fetch the blobs
   of one file in parallel.

Every restic is run with `--no-lock`, so an export never stands in the way of the
service's forget and prune, and on one core, as the service runs its own. A batch
whose restic fails is tried again three times, fifteen seconds apart. The scratch
space is `/var/tmp/backup-export/<export id>/`: outside `/home/user`, so in no backup,
and on disk. It holds the listing and at most one batch, and is removed when the
export ends, however it ends.

The zip holds the backup's tree as restic holds it: files and directories, each with
its mode and its time (a time before 1980 is moved to 1980, the earliest a zip holds),
and symbolic links, each kept as a link, with no time of its own. A device, a socket
and a named pipe are left out.

An entry whose name is not valid UTF-8 is kept, and each byte of its name that is not
is U+FFFD in the zip. restic lists each such byte as U+FFFD too, which is not what the
name holds, so the pattern that names such an entry takes any one character in that
byte's place. No `restic dump` can be handed such a name, so a file of that kind is
restored by its pattern however large it is, and it alone may take a batch past
256 MiB.

`export_plan` and `export` use the Python standard library and the `restic` binary
alone.
