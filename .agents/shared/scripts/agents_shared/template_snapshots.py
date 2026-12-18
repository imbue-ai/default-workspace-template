"""Where a published template's own history ends and its template base begins.

A published template's repo holds the template's history plus one snapshot commit per
published version, each parented on the one before and the first on the template base.
Shared by the publisher's update assembly and the adopter's review.
"""

# The subject every published snapshot commit starts with.
SNAPSHOT_SUBJECT_PREFIX = "template:"


def base_under_snapshots(first_parent_log: str) -> str | None:
    """The newest commit under the snapshot commits, or None when there is none.

    `first_parent_log` is `git log --first-parent --format='%H %s' <tip>` output.
    """
    for line in first_parent_log.splitlines():
        sha, _, subject = line.partition(" ")
        if not subject.startswith(SNAPSHOT_SUBJECT_PREFIX):
            return sha
    return None
