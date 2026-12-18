Adopting a template and updating an adopted one share two new scripts in `.agents/shared/scripts/agents_shared/`, in place of procedures each skill carried in prose:

- `merge_template.py` merges the fetched template in a throwaway worktree, keeps the workspace's own `docs/VERSION_HISTORY.md` where the template's empty one collides with it, checks the merged tree boots, and on `land` fast-forwards the live tree onto the checked commit and stamps skill exemptions. `use-template` and `update-installed-template` call it instead of each carrying the same worktree, boot-check and landing steps. An update refuses a template that shares no history with the workspace, and a landing refuses a live tree that moved since the trial.

- `record_adoption.py` writes `update-installed-template`'s `## Adopted templates` line, idempotent per version, in place of a prose recording contract.

The boot check itself moves to `supervisord_boot_check.py`, which `publish-template`'s assembly now also uses.
