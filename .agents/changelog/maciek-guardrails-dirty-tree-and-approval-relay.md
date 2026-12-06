The worker launcher's dirty-tree check judges untracked files by the repository's own `.gitignore` files only, so an excludes file, `.git/info/exclude` or `status.showUntrackedFiles` set from outside the repository no longer hides an uncommitted file from it; its refusal says the user's unsaved files are committed too, in a commit of their own, and that a change is never hidden from git.

The lead skills (`launch-task`, `heal-creation`, `crystallize-creation`, `update-creation`) and `harden-lead.md` say the same where they say to commit before dispatching.

`lead-proxy.md` says only the user's reply to the approval question approves a `final-creation` gate: an earlier go-ahead or a message about something else is never relayed to the worker as a yes, and a reply says "approved" or "the user confirmed" only when the user did.
