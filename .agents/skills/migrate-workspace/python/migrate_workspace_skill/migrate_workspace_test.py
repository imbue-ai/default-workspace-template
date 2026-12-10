from __future__ import annotations

from pathlib import Path

from migrate_workspace_skill import checkpoints, legacy_paths, migrate_workspace


def test_shared_options_survive_being_passed_before_the_subcommand() -> None:
    # A subparser re-applies its own defaults over the top-level parser's
    # namespace, so a concrete default on the shared parent would silently discard
    # a flag given before the subcommand -- writing checkpoints to the wrong
    # directory with no error. SUPPRESS plus checkpoint_dir_value is what keeps
    # both positions working.
    parser = migrate_workspace.build_parser()

    before = parser.parse_args(
        ["--checkpoint-dir", "/tmp/BEFORE", "--refresh", "map-paths"]
    )
    assert checkpoints.checkpoint_dir_value(before) == Path("/tmp/BEFORE")
    assert getattr(before, "refresh", False) is True

    after = parser.parse_args(
        ["map-paths", "--checkpoint-dir", "/tmp/AFTER", "--refresh"]
    )
    assert checkpoints.checkpoint_dir_value(after) == Path("/tmp/AFTER")
    assert getattr(after, "refresh", False) is True

    neither = parser.parse_args(["map-paths"])
    assert checkpoints.checkpoint_dir_value(neither) == Path(
        legacy_paths.CURRENT_REPO_ROOT, checkpoints.DEFAULT_CHECKPOINT_DIR
    )
    assert getattr(neither, "refresh", False) is False
