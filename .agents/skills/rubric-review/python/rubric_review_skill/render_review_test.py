from pathlib import Path

import pytest
from rubric_review_skill import render_core, render_review

# python/rubric_review_skill/render_review_test.py -> the skill directory.
_SKILL_DIR = Path(__file__).resolve().parents[2]

_MINIMAL_RUBRIC = """
name = "sample"
title = "Sample"
scale = "score"
purpose = "Does it work."
method = "Drive it."

[[criterion]]
id = "S1"
title = "First"
best = "It is right."

[[criterion]]
id = "S2"
title = "Second"
best = "It is also right."
"""

_VERDICT_RUBRIC = """
name = "gate"
title = "Gate"
scale = "verdict"
purpose = "Did the gates pass."
method = "Run them."

[[criterion]]
id = "G1"
title = "Suite green"
best = "The suite passes."
"""

_MINIMAL_REVIEW = """
slug = "thing"
title = "Thing"
tagline = "A thing."
date = "2026-01-01"
context = "Some context."
verdict = "It is fine."

[[pass]]
rubric = "sample"
label = "Sample"
round = "Round 1"
premise = "Drove it."

[[pass.score]]
id = "S1"
title = "First"
maps_to = "S1"
pre = 3
post = 5

[[pass.score]]
id = "S2"
title = "Second"
maps_to = "S2"
pre = 4
post = 5
"""


def _write_skill(root: Path, rubrics: dict[str, str], reviews: dict[str, str]) -> Path:
    """Lay out a throwaway skill directory so tests never touch the real one."""
    (root / "rubrics").mkdir(parents=True)
    (root / "reviews").mkdir(parents=True)
    for name, text in rubrics.items():
        (root / "rubrics" / f"{name}.toml").write_text(text, encoding="utf-8")
    for name, text in reviews.items():
        (root / "reviews" / f"{name}.toml").write_text(text, encoding="utf-8")
    return root


def test_totals_are_summed_from_the_marks(tmp_path: Path) -> None:
    root = _write_skill(
        tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": _MINIMAL_REVIEW}
    )

    documents = render_core.build_documents(root)

    # 3+4 in, 5+5 out, over two criteria worth five marks each.
    assert "**7/10**" in documents["review-thing.md"]
    assert "**10/10**" in documents["review-thing.md"]


def test_a_stated_total_that_contradicts_the_marks_is_rejected(tmp_path: Path) -> None:
    """The cross-check that caught two real arithmetic errors in the example."""
    review = _MINIMAL_REVIEW.replace(
        'premise = "Drove it."', 'premise = "Drove it."\nexpected_pre_total = 9'
    )
    root = _write_skill(tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": review})

    with pytest.raises(render_core.ReviewConsistencyError) as err:
        render_core.build_documents(root)

    assert "sum to a pre-total of 7" in str(err.value)
    assert "states 9" in str(err.value)


def test_a_stated_total_that_matches_the_marks_is_accepted(tmp_path: Path) -> None:
    review = _MINIMAL_REVIEW.replace(
        'premise = "Drove it."', 'premise = "Drove it."\nexpected_pre_total = 7'
    )
    root = _write_skill(tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": review})

    documents = render_core.build_documents(root)

    assert "**7/10**" in documents["review-thing.md"]


def test_a_score_mapping_to_a_nonexistent_criterion_is_rejected(tmp_path: Path) -> None:
    review = _MINIMAL_REVIEW.replace('maps_to = "S2"', 'maps_to = "S99"')
    root = _write_skill(tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": review})

    with pytest.raises(render_core.ReviewConsistencyError) as err:
        render_core.build_documents(root)

    assert "S99" in str(err.value)


def test_an_unmapped_score_is_allowed(tmp_path: Path) -> None:
    """App-specific criteria with no reusable equivalent must stay expressible."""
    review = _MINIMAL_REVIEW.replace('maps_to = "S2"\n', "")
    root = _write_skill(tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": review})

    documents = render_core.build_documents(root)

    assert "| S2 | Second | -- | 4 | 5 |" in documents["review-thing.md"]


def test_a_review_naming_an_unknown_rubric_is_rejected(tmp_path: Path) -> None:
    review = _MINIMAL_REVIEW.replace('rubric = "sample"', 'rubric = "nope"')
    root = _write_skill(tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": review})

    with pytest.raises(render_core.RubricNotFoundError) as err:
        render_core.build_documents(root)

    assert "nope" in str(err.value)


def test_a_finding_citing_an_unscored_criterion_is_rejected(tmp_path: Path) -> None:
    review = (
        _MINIMAL_REVIEW
        + """
[[pass.finding]]
id = "F1"
title = "Something"
criteria = ["S1", "S7"]
status = "fixed"
detail = "Fixed it."
"""
    )
    root = _write_skill(tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": review})

    with pytest.raises(render_core.ReviewConsistencyError) as err:
        render_core.build_documents(root)

    assert "S7" in str(err.value)


def test_a_scored_rubric_rejects_a_missing_mark(tmp_path: Path) -> None:
    review = _MINIMAL_REVIEW.replace("pre = 4\npost = 5", "post = 5")
    root = _write_skill(tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": review})

    with pytest.raises(render_core.ReviewConsistencyError) as err:
        render_core.build_documents(root)

    assert "needs both pre and post marks" in str(err.value)


def test_a_verdict_rubric_rejects_numeric_marks(tmp_path: Path) -> None:
    review = _MINIMAL_REVIEW.replace('rubric = "sample"', 'rubric = "gate"').replace(
        'id = "S1"\ntitle = "First"\nmaps_to = "S1"',
        'id = "G1"\ntitle = "First"\nmaps_to = "G1"',
    )
    root = _write_skill(
        tmp_path,
        {"sample": _MINIMAL_RUBRIC, "gate": _VERDICT_RUBRIC},
        {"thing": review},
    )

    with pytest.raises(render_core.ReviewConsistencyError) as err:
        render_core.build_documents(root)

    assert "pass/flag" in str(err.value)


def test_a_verdict_rubric_counts_passes_and_flags(tmp_path: Path) -> None:
    review = """
slug = "thing"
title = "Thing"
tagline = "A thing."
date = "2026-01-01"
context = "Some context."
verdict = "It is fine."

[[pass]]
rubric = "gate"
label = "Gate"
round = "Round 1"
premise = "Ran them."

[[pass.score]]
id = "G1"
title = "Suite green"
maps_to = "G1"
verdict = "flag"
"""
    root = _write_skill(tmp_path, {"gate": _VERDICT_RUBRIC}, {"thing": review})

    documents = render_core.build_documents(root)

    assert "0 passed, 1 flagged" in documents["review-thing.md"]


def test_a_rubric_filed_under_the_wrong_name_is_rejected(tmp_path: Path) -> None:
    root = _write_skill(tmp_path, {"mislabelled": _MINIMAL_RUBRIC}, {})

    with pytest.raises(render_core.DocumentParseError) as err:
        render_core.build_documents(root)

    assert "filed as 'mislabelled'" in str(err.value)


def test_duplicate_criterion_ids_are_rejected(tmp_path: Path) -> None:
    rubric = _MINIMAL_RUBRIC.replace('id = "S2"', 'id = "S1"')
    root = _write_skill(tmp_path, {"sample": rubric}, {})

    with pytest.raises(render_core.DocumentParseError) as err:
        render_core.build_documents(root)

    assert "duplicate criterion id 'S1'" in str(err.value)


def test_malformed_toml_names_the_offending_file(tmp_path: Path) -> None:
    root = _write_skill(tmp_path, {"sample": "name = [unclosed"}, {})

    with pytest.raises(render_core.DocumentParseError) as err:
        render_core.build_documents(root)

    assert "sample.toml" in str(err.value)


def test_a_pipe_in_a_title_cannot_break_the_table(tmp_path: Path) -> None:
    rubric = _MINIMAL_RUBRIC.replace('title = "First"', 'title = "A | B"')
    root = _write_skill(tmp_path, {"sample": rubric}, {})

    documents = render_core.build_documents(root)

    assert "A \\| B" in documents["rubric-sample.md"]


def test_html_is_self_contained_and_carries_no_script(tmp_path: Path) -> None:
    root = _write_skill(
        tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": _MINIMAL_REVIEW}
    )

    documents = render_core.build_documents(root)

    page = documents["review-thing.html"]
    assert "<script" not in page
    assert "http://" not in page and "https://" not in page
    assert "<style>" in page
    assert "<table>" in page


def test_html_escapes_a_title_that_looks_like_markup(tmp_path: Path) -> None:
    review = _MINIMAL_REVIEW.replace('title = "Thing"', 'title = "<b>Thing</b>"', 1)
    root = _write_skill(tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": review})

    documents = render_core.build_documents(root)

    assert "<title>&lt;b&gt;Thing&lt;/b&gt;" in documents["review-thing.html"]


def test_check_reports_a_stale_document(tmp_path: Path) -> None:
    root = _write_skill(
        tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": _MINIMAL_REVIEW}
    )
    out_dir = tmp_path / "docs"
    documents = render_core.build_documents(root)
    render_core.write_documents(documents, out_dir)
    (out_dir / "review-thing.md").write_text("tampered", encoding="utf-8")

    stale = render_core.find_stale_documents(documents, out_dir)

    assert stale == [out_dir / "review-thing.md"]


def test_check_passes_on_freshly_written_documents(tmp_path: Path) -> None:
    root = _write_skill(
        tmp_path, {"sample": _MINIMAL_RUBRIC}, {"thing": _MINIMAL_REVIEW}
    )
    out_dir = tmp_path / "docs"
    documents = render_core.build_documents(root)
    render_core.write_documents(documents, out_dir)

    assert render_core.find_stale_documents(documents, out_dir) == []


def test_a_directory_with_no_rubrics_is_rejected(tmp_path: Path) -> None:
    root = _write_skill(tmp_path, {}, {})

    with pytest.raises(render_core.DocumentParseError) as err:
        render_core.build_documents(root)

    assert "contains no rubrics" in str(err.value)


def test_the_committed_documents_are_up_to_date_with_the_committed_data() -> None:
    """The published docs must be reproducible from the published sources."""
    documents = render_core.build_documents(_SKILL_DIR)

    stale = render_core.find_stale_documents(documents, _SKILL_DIR / "docs")

    assert stale == []


def test_the_worked_example_survives_every_consistency_check() -> None:
    """The shipped review is the proof the checks are usable, not just strict."""
    documents = render_core.build_documents(_SKILL_DIR)

    review_markdown = documents["review-shared-apps.md"]
    # The repositioning is the finding the example exists to show.
    assert "34/50" in review_markdown
    assert set(documents) >= {
        "rubric-product.md",
        "rubric-design.md",
        "rubric-marketing.md",
        "rubric-engineering.md",
        "review-shared-apps.md",
    }


def test_the_cli_check_command_succeeds_on_the_committed_state() -> None:
    assert render_review.main(["check"]) == 0


def test_the_cli_reports_a_bad_directory_without_raising(tmp_path: Path) -> None:
    assert render_review.main(["check", "--skill-dir", str(tmp_path)]) == 1
