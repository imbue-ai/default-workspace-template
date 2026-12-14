# Contention between passes: taking over a pass whose holder is gone

How you become the lead of a pass whose holder stopped while its worker is
still there. `lead-proxy.md` below is
`.agents/shared/references/lead-proxy.md`, and `harden-contention.md` is
`.agents/shared/references/harden-contention.md`.

1. Its task file is the one the dispatching skill writes:
   `data/.tasks/harden/<worker-name>/task.md` for an update or heal pass,
   `data/.tasks/update-self/task.md` for update-self,
   `data/.tasks/migrate-workspace/task.md` for migrate-workspace. Its
   `lead_work_dir` must be your own checkout (`$MNGR_AGENT_WORK_DIR`; the chats
   of one workspace share it), since the worker delivers every report there.
   If it names another checkout, you cannot receive its reports, so no one
   here can lead it: read
   `.agents/shared/references/harden-contention/supersede.md` and supersede
   the pass instead as it says, although its worker is still there. An
   update or heal pass's `creations` are the `$CREATIONS` you lead it with.
2. Move the ticket to yourself, and say why on it. When commits of your own
   brought you here, the note also names them and the creations they change,
   which may reach past the pass's own; with none of your own, leave that
   sentence out:

   ```bash
   tk assign <their-ticket-id>
   ```

   ```bash
   tk add-note <their-ticket-id> "Holder <holder> is gone; taken over by $MNGR_AGENT_NAME. Commits <range> also change <the creations your commits change>."
   ```

   Then label the worker as yours. The `lead_agent` label is how the
   single-flight check finds you once you are renamed, and how the user's chat
   list files the worker under the chat leading it; `lead_agent_id` is how a
   recurring chat knows the worker is this run's, not an ended one's:

   ```bash
   mngr label <worker-name> -l lead_agent=${MINDS_CHAT_ID:-$MNGR_AGENT_ID} -l lead_agent_id=$MNGR_AGENT_ID
   ```

   From here you follow the dispatching skill's steps with the pass's names
   in place of the ones that skill derives: `<their-ticket-id>` is the ticket
   it closes when the pass ends (`$TICKET_ID` in `update-creation` and
   `heal-creation`), and `<worker-name>` the worker whose branch
   (`mngr/<worker-name>`) it merges and which it destroys.
3. Find what the worker last said. A report waiting at the task file's
   `finish_report_path` is unread, and the poll in step 4 hands it to you.
   Otherwise its last report is the newest file in `consumed/` beside it that
   arrived after this worker was created (an earlier pass under the same name
   leaves its reports there too):

   ```bash
   mngr list --format jsonl > /tmp/harden-agents.jsonl || exit 2
   CREATED=$(jq -r 'select(.name == "<worker-name>") | .create_time' /tmp/harden-agents.jsonl)
   [ -n "$CREATED" ] || exit 1
   find "$(dirname <finish_report_path>)/consumed" -maxdepth 1 -type f -newermt "$CREATED" \
       -printf '%T@ %p\n' | sort -n | sed -n '$s/^[^ ]* //p'
   ```

   It prints that report's path. Exit 1 means no agent has the worker's
   name, so the worker is gone: read `supersede.md`, beside this file, and
   supersede the pass instead.
   Exit 2 means the agent list could not be read, which says nothing about the
   worker: run the block again. No
   output means the worker has reported nothing yet. A worker that is
   RUNNING was answered (a `done` it is catching up on, say), and its next
   report reaches you through the poll in step 4. Otherwise the holder read
   that report but stopped before acting on it. First read what the
   dispatching skill's poll step has its lead read before acting on a report,
   then act on it now, by what it is:
   - A `gate` or `question` was never answered. Read `lead-proxy.md`
     ("Deciding: answer gate yourself vs. escalate") and handle it as it
     says.
   - A `done` was never merged: take the dispatching skill's own step for
     `done` now, to its end. In `update-creation` and `heal-creation` that is
     Step 4: its checks before merge ("Before merge: lease, freshness,
     conflicts" in `harden-contention.md`), which catch the pass up when your
     commits moved its base, and the check for records the user already has
     (`harden-lead.md`, "Before a merge: records the user already has"), then
     the merge, the go-live, closing the ticket, and the one line to the
     user. `update-self` and `migrate-workspace` each end a pass in steps of
     their own.
   - For a `no-update-needed` or `stuck`, read `lead-proxy.md` ("Terminal
     status: act and stop polling") and handle it as it says.

   A worker that crashed restarts with your reply, or with `continue` when
   there is nothing to answer.
4. Unless step 3 ended the pass, arm the poll (`lead-proxy.md`, "Polling
   for the next report") and drive the pass to its end as its lead,
   through the dispatching skill's remaining steps, closing the ticket
   included.
   Your own commits need nothing extra: the freshness check at merge time
   finds them, and the pass is caught up, adding any of your creations it
   does not cover (the note in step 2 names them).
