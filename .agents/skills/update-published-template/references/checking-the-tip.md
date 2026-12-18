# Checking the published tip before an update

Two checks, both in `/home/user/workspace` against the tip Step 2 fetched.
Either finding stops the update until the user decides; never overwrite or
work around it.

## Contents

- The tip is the version this workspace last pushed
- The published repo does not carry this workspace's history

## The tip is the version this workspace last pushed

The published tree should still be the clean `v<n>` snapshot this workspace
pushed. Read the manifest at the tip (`template.md`, or an older-format tip's
`inspiration-<slug>.md`) and confirm its front matter's `version:` is `v<n>`,
the ledger's current version, and that the tip is a single template
snapshot on a template base: `git rev-list --count "$PUBLISHED_TIP"` is more
than 1, and the tip's subject starts `template:`.

```bash
git show "$PUBLISHED_TIP:template.md" | sed -n '1,20p'
git log -1 --format=%s "$PUBLISHED_TIP"
```

If the published version is HIGHER than the ledger's `n` (someone published a
newer version out of band), or the tip carries commits an adopter pushed (its
subject is not a `template:` snapshot, or unexpected paths changed), stop and
tell the user: do not overwrite an out-of-band change. Reconcile first, by
re-reading the ledger or re-anchoring on the version actually published. The
ledger records the source commit, not the published one, so this version and
shape check is the integrity gate.

## The published repo does not carry this workspace's history

A template published on the wrong base (an `update-self:` merge commit instead
of its upstream parent) shipped everything the workspace had built before that
update, in its tree and its history. The published base is the newest commit
under the `template:` snapshots, and it must not descend from this workspace's
own `Initial workspace commit` (being that commit is fine). `--origin` resolves
that marker, and takes the NEWEST: a workspace created from a published
template also carries the source workspace's marker further down, and a
correct base descends from that one.

```bash
PUBLISHED_BASE="$(git log --first-parent --format='%H %s' "$PUBLISHED_TIP" \
    | awk '$2 != "template:" {print $1; exit}')"
INITIAL="$(python3 .agents/shared/scripts/agents_shared/resolve_template_base.py --origin)"
if [ -z "$PUBLISHED_BASE" ]; then
    echo "NO BASE"
elif [ -n "$INITIAL" ] && [ "$INITIAL" != "$PUBLISHED_BASE" ] \
    && git merge-base --is-ancestor "$INITIAL" "$PUBLISHED_BASE"; then
    echo "CONTAINS $INITIAL"
fi
```

Note `PUBLISHED_BASE`. A clean repo prints nothing and exits 0: read the
output, not the exit code.

- `NO BASE`: the tip is `template:` snapshots all the way down, a parentless
  publish that `push_snapshot.py` cannot make, and the question cannot be
  answered. Stop and tell the user rather than reading it as clean.
- `CONTAINS`: stop and tell the user plainly that the published repo holds
  this workspace's own commits (other apps, and anything committed before its
  base), and that an update cannot remove them: a new commit on top leaves the
  history in place. The remedy is theirs: make the repo private or delete it,
  then publish afresh with `publish-template`. Never update, force-push or
  rewrite the repo yourself.
