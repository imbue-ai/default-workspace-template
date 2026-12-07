# A pass the careful flow dispatched for a critical app

The careful flow uses `update-creation`'s Steps 1-3 for the orchestration
core, creates the worker at approval on the branch the lead already built up,
and owns the go-live through the atomic update apply. What differs from an ordinary update pass:

- **The task file carries no `## Change origin` marker, and the worker runs no
  gate.** The careful flow already got the user's approval through its live
  preview loop, so re-arming the gate would ask them to approve the same thing twice --
  and writing the marker anyway, or telling the worker in the task body to
  follow it, puts the gate back. Every other task file needs the marker.
- **The launch passes `--branch`**, so the worker checks out and extends the
  branch the lead already built up instead of branching anew. The careful flow
  has the command, and the `diff_base` its task file takes.
- **Step 4 is not yours here: do not merge or go live from `update-creation`.**
  The careful flow drives the live preview loop and the go-live through the
  atomic update apply, and tears the worker down itself.
