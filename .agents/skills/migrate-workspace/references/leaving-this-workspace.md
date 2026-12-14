# When the user asks from the workspace being left

The user asked to move to a new workspace, and you are in the one they are
leaving. Do exactly two things and stop:

1. Create the fresh workspace through the `imbue-studio` skill (`POST
   /api/v1/workspaces` with the template `git_url` and a `branch` read from
   `GET /api/v1/app/version`, then poll `operations/create/<op>` until
   `DONE`). Leave every `backup_*` field unset.
2. Tell the user plainly: the new workspace is ready, open it, and ask its
   agent to bring everything over from this one. Name this workspace so they
   can say which.

Do not copy anything yourself. The new workspace's agent owns the rest, and a
handoff the user can see is the point.
