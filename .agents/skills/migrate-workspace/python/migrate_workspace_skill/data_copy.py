"""What of the old workspace's ``data/`` the copy leaves behind.

Holds the ``data-excludes`` subcommand.
"""

from __future__ import annotations

import argparse

from migrate_workspace_skill.source_layout import LAYOUT_CURRENT, LAYOUT_PRE_DECLUTTER

# The files under the data tree's secrets directory that are identity minted
# for one workspace rather than user content, so the copy must leave them
# behind: a backup repository keyed by the old workspace's own random password
# (the credentials in use, those of a setup it had not finished, and every copy
# it kept aside, any of which this workspace's own backup setup would otherwise
# install as its own), a tunnel minted per agent id, and the published share's
# whole identity (its relay materials, auth label, gateway signing key, grants
# document, grantee identities, TLS material, and the visiting-agent registry).
# Copying any of the share files would make this workspace present the old
# one's hostname and certificate and have two machines claim one share.
DATA_SECRETS_EXCLUDED_FROM_COPY = (
    "restic.env",
    "restic.env.*",
    "cloudflare_tunnel.env",
    "share.env",
    "share_auth_label",
    "share_gateway_signing_key",
    "share_grants.toml",
    "share_grants.toml.lock",
    "share_identities.json",
    "share_tls/",
    "agent_access/",
)

# The secrets directory under each layout's data root (``data/`` here,
# ``runtime/`` on a pre-declutter source).
SECRETS_DIR_BY_LAYOUT = {LAYOUT_CURRENT: ".secrets", LAYOUT_PRE_DECLUTTER: "secrets"}

# What the source keeps about its own machine that this workspace would read as
# its own, relative to the source's data root: what its backup setup records of
# the repository it was asked for, what its boot records of the initial data it
# was created with, and what its update dispatcher and update
# routes record of its own runs (the run and its verdict, the armed schedule,
# the last dispatch and start, the version its checkout was read at, when it
# last fetched its template's release tags, the last version a client named).
# This workspace's dispatcher arms its own updates from those files, so a
# copied one would hold an update back, arm one to the version already here,
# or start one in this workspace's window. Its boot
# applies each part of its own initial data once by the record it keeps, so the
# source's record would have it apply a document it kept all over again, or
# read as failed for a part the source failed. The update
# settings and the version the owner skipped are the workspace's own and come
# over. A pre-declutter source has none of this.
_MACHINE_STATE_EXCLUDED_BY_LAYOUT = {
    LAYOUT_CURRENT: (
        ".state/backup_setup/",
        ".state/initial_data/",
        ".state/update-apply/run.json",
        ".state/update-apply/schedule.json",
        ".state/update-apply/schedule-origin.json",
        ".state/update-apply/last-dispatch.json",
        ".state/update-apply/last-start.json",
        ".state/update-apply/installed-version.json",
        ".state/update-apply/release-tags-fetch.json",
        ".state/update-apply/client-ceiling.json",
        ".state/update-apply/watchdog.json",
        ".state/update-apply/dispatch-attempt.json",
    )
}


# What the source's agents kept of their own runs, relative to its data root: the scratch of
# the flows whose single-flight checks would find it here and take it for a run in flight
# (an update's, this migration's own), the background commands its chats started, and every
# step record -- the progress markers private to the chat turn that made them, which a
# recreated chat would be reminded of as its own open work. The owner's regular tickets come
# over.
_RUN_STATE_EXCLUDED_BY_LAYOUT = {
    LAYOUT_CURRENT: (
        ".tasks/update-self/",
        ".tasks/migrate-workspace/",
        ".tasks/run-in-background/",
        ".tickets/*-step-*",
    )
}


def data_rsync_exclude_args(layout: str) -> list[str]:
    """The ``--exclude`` flags an rsync of the source's data root takes: one per excluded secret, one
    per piece of the source's own machine state (its backup setup's, its initial data's, and its
    update runs'), and one per piece of its agents' run state.

    Anchored at the data root (the leading ``/``), so a user file that happens
    to share a name elsewhere in the tree still comes over.
    """
    secrets_dir = SECRETS_DIR_BY_LAYOUT[layout]
    return [
        *(
            f"--exclude=/{secrets_dir}/{name}"
            for name in DATA_SECRETS_EXCLUDED_FROM_COPY
        ),
        *(
            f"--exclude=/{path}"
            for path in _MACHINE_STATE_EXCLUDED_BY_LAYOUT.get(layout, ())
        ),
        *(
            f"--exclude=/{path}"
            for path in _RUN_STATE_EXCLUDED_BY_LAYOUT.get(layout, ())
        ),
    ]


def cmd_data_excludes(args: argparse.Namespace) -> int:
    print(" ".join(data_rsync_exclude_args(args.layout)))
    return 0
