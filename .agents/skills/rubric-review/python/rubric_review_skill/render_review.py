"""Render rubrics and filled-in reviews into Markdown and standalone HTML.

Usage (from the repo root):

    uv run --no-sync .agents/skills/rubric-review/python/rubric_review_skill/render_review.py render [--skill-dir DIR] [--out-dir DIR]
    uv run --no-sync .agents/skills/rubric-review/python/rubric_review_skill/render_review.py check  [--skill-dir DIR] [--out-dir DIR]

`render` writes docs/ from rubrics/ and reviews/; `check` re-renders into memory and
fails when the committed docs differ. The rules a review must satisfy live in
render_core.

Exit codes: 0 = success; 1 = invalid input, or (for `check`) the committed
output is stale; 2 = usage error.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

# python/rubric_review_skill/render_review.py -> the skill directory holding rubrics/ and reviews/.
_DEFAULT_SKILL_DIR = Path(__file__).resolve().parents[2]


def main(argv: Sequence[str] | None = None) -> int:
    # Imported here, not at the top: render_core builds pydantic models, and a one-off that
    # only needs `--help` or a usage error should not pay for pydantic.
    from rubric_review_skill import render_core

    parser = argparse.ArgumentParser(
        description="Render rubrics and filled-in reviews into Markdown and HTML."
    )
    parser.add_argument("command", choices=("render", "check"))
    parser.add_argument(
        "--skill-dir",
        type=Path,
        default=None,
        help="Skill directory holding rubrics/ and reviews/ (default: this skill's)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help=f"Where documents are written (default: <skill-dir>/{render_core.DOCS_DIRNAME})",
    )
    args = parser.parse_args(argv)

    skill_dir = args.skill_dir if args.skill_dir is not None else _DEFAULT_SKILL_DIR
    out_dir = (
        args.out_dir
        if args.out_dir is not None
        else skill_dir / render_core.DOCS_DIRNAME
    )

    try:
        documents = render_core.build_documents(skill_dir)
        match args.command:
            case "render":
                written = render_core.write_documents(documents, out_dir)
                print(f"rendered {len(written)} documents into {out_dir}")
            case "check":
                stale = render_core.find_stale_documents(documents, out_dir)
                if stale:
                    raise render_core.StaleOutputError(stale)
                print(f"ok: {len(documents)} documents match their source data")
    except render_core.RenderReviewError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
