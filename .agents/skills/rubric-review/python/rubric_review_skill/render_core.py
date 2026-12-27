"""Render rubrics and filled-in reviews into Markdown and standalone HTML.

The rubrics and the reviews are both plain TOML. This script is what makes a
rendered review *verifiable* rather than merely readable:

  - every criterion a review scores may declare `maps_to`, and that id must
    resolve to a real criterion in the named rubric;
  - a `score`-scale rubric demands numeric pre/post marks in range, and a
    `verdict`-scale rubric demands a pass/flag verdict -- never a mix;
  - every total printed in the output is **computed** from the individual
    marks, never transcribed;
  - a pass may declare `expected_pre_total` / `expected_post_total`, and the
    render fails if the arithmetic disagrees with them. That is how a review
    transcribed from an older document proves it was copied faithfully;
  - every finding names the criteria it belongs to, and those ids must exist in
    the same pass.

So the published documents are a pure function of the published data, and
`check` re-renders into memory and diffs against what is committed. A reader who
does not trust the write-up can re-run it and get the same bytes.

The command line is `render_review.py`, beside this module.
"""

import html
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

from markdown_it import MarkdownIt
from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_MARK = 5
MIN_MARK = 0

_RUBRICS_DIRNAME = "rubrics"
_REVIEWS_DIRNAME = "reviews"
DOCS_DIRNAME = "docs"


class RenderReviewError(Exception):
    """Base exception for this script's own failures."""


class RubricNotFoundError(RenderReviewError, KeyError):
    """Raised when a review names a rubric that does not exist."""

    def __init__(self, rubric_name: str, known: Sequence[str]) -> None:
        self.rubric_name = rubric_name
        super().__init__(
            f"review references unknown rubric {rubric_name!r} "
            f"(known rubrics: {', '.join(sorted(known))})"
        )


class DocumentParseError(RenderReviewError, ValueError):
    """Raised when a rubric or review file is not valid for its schema."""

    def __init__(self, path: Path, detail: str) -> None:
        self.path = path
        super().__init__(f"{path}: {detail}")


class ReviewConsistencyError(RenderReviewError, ValueError):
    """Raised when a review's own numbers or references do not hold up."""

    def __init__(self, review_slug: str, pass_label: str, detail: str) -> None:
        self.review_slug = review_slug
        super().__init__(f"{review_slug} / {pass_label}: {detail}")


class StaleOutputError(RenderReviewError, ValueError):
    """Raised by `check` when a committed document no longer matches its source."""

    def __init__(self, stale: Sequence[Path]) -> None:
        self.stale = tuple(stale)
        rendered = "\n".join(f"  - {path}" for path in self.stale)
        super().__init__(
            "committed output is out of date with its source data:\n"
            f"{rendered}\n"
            "Re-run `render_review.py render` and commit the result."
        )


class FrozenDocumentModel(BaseModel):
    """Immutable, strict base for every rubric and review model."""

    model_config = ConfigDict(
        frozen=True, extra="forbid", arbitrary_types_allowed=False
    )


NonEmptyString = Annotated[str, Field(min_length=1)]
Mark = Annotated[int, Field(ge=MIN_MARK, le=MAX_MARK)]

RubricScale = Literal["score", "verdict"]
Verdict = Literal["pass", "flag"]
FindingStatus = Literal["fixed", "verified", "open", "deferred"]


class Criterion(FrozenDocumentModel):
    """One row of a rubric: the thing being judged, and what full marks mean."""

    id: NonEmptyString = Field(description="Short criterion id, e.g. P0 or EN3")
    title: NonEmptyString = Field(description="What this criterion judges")
    best: NonEmptyString = Field(description="What a top mark means, concretely")
    group: str = Field(
        default="",
        description="Optional grouping, so one rubric can cover several deliverables",
    )


class Rubric(FrozenDocumentModel):
    """A reusable, product-agnostic scoring checklist."""

    name: NonEmptyString = Field(description="Filename stem and reference key")
    title: NonEmptyString = Field(description="Display title")
    scale: RubricScale = Field(description="How criteria are marked")
    purpose: NonEmptyString = Field(description="What question this rubric answers")
    method: NonEmptyString = Field(description="How to run this rubric honestly")
    criterion: tuple[Criterion, ...] = Field(description="The criteria, in order")
    catches: tuple[str, ...] = Field(
        default=(), description="Real defects this rubric has caught"
    )


class Score(FrozenDocumentModel):
    """One criterion as actually marked in a review pass."""

    id: NonEmptyString = Field(description="Criterion id as used in this review")
    title: NonEmptyString = Field(description="The criterion as worded in this review")
    maps_to: str = Field(
        default="",
        description="Criterion id in the reusable rubric this corresponds to, if any",
    )
    pre: Mark | None = Field(default=None, description="Mark before the pass's fixes")
    post: Mark | None = Field(default=None, description="Mark after the pass's fixes")
    verdict: Verdict | None = Field(
        default=None, description="Pass or flag, for a verdict-scale rubric"
    )
    note: str = Field(default="", description="Why this mark, in one line")


class Finding(FrozenDocumentModel):
    """Something the pass found, and what was done about it."""

    id: NonEmptyString = Field(description="Short finding id, e.g. PF1")
    title: NonEmptyString = Field(description="The defect in one line")
    criteria: tuple[str, ...] = Field(description="Score ids this finding belongs to")
    status: FindingStatus = Field(description="What happened to it")
    detail: NonEmptyString = Field(description="The full write-up, in Markdown")
    evidence: str = Field(default="", description="What this was checked against")


class PassNote(FrozenDocumentModel):
    """A titled aside that is not a finding -- a deferral, a method caveat."""

    title: NonEmptyString = Field(description="What this note is about")
    text: NonEmptyString = Field(description="The note itself, in Markdown")


class Strength(FrozenDocumentModel):
    """Something the pass confirmed was already right."""

    text: NonEmptyString = Field(description="The strength, in one line")


class ReviewPass(FrozenDocumentModel):
    """One rubric applied to one deliverable at one point in time."""

    rubric: NonEmptyString = Field(description="Name of the rubric applied")
    label: NonEmptyString = Field(description="Display label for this pass")
    round: NonEmptyString = Field(description="Which review round this belongs to")
    premise: NonEmptyString = Field(
        description="What was reviewed, how, and what 'pre' means"
    )
    groups: tuple[str, ...] = Field(
        default=(), description="Rubric groups this pass covers, if the rubric groups"
    )
    expected_pre_total: int | None = Field(
        default=None, description="Total the source document stated, for cross-checking"
    )
    expected_post_total: int | None = Field(
        default=None, description="Total the source document stated, for cross-checking"
    )
    score: tuple[Score, ...] = Field(description="The marks, in order")
    finding: tuple[Finding, ...] = Field(default=(), description="What it turned up")
    note: tuple[PassNote, ...] = Field(default=(), description="Titled asides")
    strength: tuple[Strength, ...] = Field(
        default=(), description="Confirmed strengths"
    )


class Review(FrozenDocumentModel):
    """A filled-in review of one product across one or more rubric passes."""

    slug: NonEmptyString = Field(description="Filename stem and output name")
    title: NonEmptyString = Field(description="What was reviewed")
    tagline: NonEmptyString = Field(description="One line on what the product is")
    date: NonEmptyString = Field(description="When the review concluded, ISO date")
    context: NonEmptyString = Field(description="The story the scores sit inside")
    verdict: NonEmptyString = Field(description="What the review concluded overall")
    evidence_note: str = Field(
        default="", description="What evidence exists and what is not published"
    )
    pass_: tuple[ReviewPass, ...] = Field(
        alias="pass", description="The passes, in order"
    )


class PassTotals(FrozenDocumentModel):
    """Computed marks for one pass. Never transcribed from the source document."""

    pre: int = Field(description="Sum of the pre marks")
    post: int = Field(description="Sum of the post marks")
    maximum: int = Field(description="Marks available across the scored criteria")
    passed: int = Field(description="Criteria marked pass, on a verdict rubric")
    flagged: int = Field(description="Criteria marked flag, on a verdict rubric")


def load_rubric(path: Path) -> Rubric:
    """Parse one rubric TOML file, raising DocumentParseError on any problem."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as err:
        raise DocumentParseError(path, f"not valid TOML: {err}") from err
    try:
        rubric = Rubric.model_validate(raw)
    except ValidationError as err:
        raise DocumentParseError(
            path, f"does not match the rubric schema: {err}"
        ) from err
    if rubric.name != path.stem:
        raise DocumentParseError(
            path, f"declares name {rubric.name!r} but is filed as {path.stem!r}"
        )
    seen: set[str] = set()
    for criterion in rubric.criterion:
        if criterion.id in seen:
            raise DocumentParseError(path, f"duplicate criterion id {criterion.id!r}")
        seen.add(criterion.id)
    return rubric


def load_review(path: Path) -> Review:
    """Parse one review TOML file, raising DocumentParseError on any problem."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as err:
        raise DocumentParseError(path, f"not valid TOML: {err}") from err
    try:
        review = Review.model_validate(raw)
    except ValidationError as err:
        raise DocumentParseError(
            path, f"does not match the review schema: {err}"
        ) from err
    if review.slug != path.stem:
        raise DocumentParseError(
            path, f"declares slug {review.slug!r} but is filed as {path.stem!r}"
        )
    return review


def compute_totals(review_pass: ReviewPass) -> PassTotals:
    """Add up a pass's marks. This is the only place a total is ever produced."""
    scored = [s for s in review_pass.score if s.pre is not None and s.post is not None]
    return PassTotals(
        pre=sum(s.pre for s in scored if s.pre is not None),
        post=sum(s.post for s in scored if s.post is not None),
        maximum=len(scored) * MAX_MARK,
        passed=sum(1 for s in review_pass.score if s.verdict == "pass"),
        flagged=sum(1 for s in review_pass.score if s.verdict == "flag"),
    )


def check_pass(review: Review, review_pass: ReviewPass, rubric: Rubric) -> PassTotals:
    """Validate one pass against its rubric and its own stated totals.

    Returns the computed totals so a caller never has to add them up twice.
    """
    known_criteria = {c.id for c in rubric.criterion}
    score_ids: set[str] = set()
    for score in review_pass.score:
        if score.id in score_ids:
            raise ReviewConsistencyError(
                review.slug, review_pass.label, f"duplicate score id {score.id!r}"
            )
        score_ids.add(score.id)
        if score.maps_to and score.maps_to not in known_criteria:
            raise ReviewConsistencyError(
                review.slug,
                review_pass.label,
                f"score {score.id!r} maps to {score.maps_to!r}, which is not a "
                f"criterion of the {rubric.name!r} rubric",
            )
        match rubric.scale:
            case "score":
                if score.pre is None or score.post is None:
                    raise ReviewConsistencyError(
                        review.slug,
                        review_pass.label,
                        f"score {score.id!r} needs both pre and post marks on the "
                        f"{rubric.name!r} rubric, which is scored 0-{MAX_MARK}",
                    )
                if score.verdict is not None:
                    raise ReviewConsistencyError(
                        review.slug,
                        review_pass.label,
                        f"score {score.id!r} carries a verdict, but the "
                        f"{rubric.name!r} rubric is scored 0-{MAX_MARK}",
                    )
            case "verdict":
                if score.verdict is None:
                    raise ReviewConsistencyError(
                        review.slug,
                        review_pass.label,
                        f"score {score.id!r} needs a verdict on the {rubric.name!r} "
                        "rubric, which is pass/flag",
                    )
                if score.pre is not None or score.post is not None:
                    raise ReviewConsistencyError(
                        review.slug,
                        review_pass.label,
                        f"score {score.id!r} carries numeric marks, but the "
                        f"{rubric.name!r} rubric is pass/flag",
                    )

    for finding in review_pass.finding:
        unknown = [c for c in finding.criteria if c not in score_ids]
        if unknown:
            raise ReviewConsistencyError(
                review.slug,
                review_pass.label,
                f"finding {finding.id!r} cites criteria not scored in this pass: "
                f"{', '.join(unknown)}",
            )

    totals = compute_totals(review_pass)
    if (
        review_pass.expected_pre_total is not None
        and totals.pre != review_pass.expected_pre_total
    ):
        raise ReviewConsistencyError(
            review.slug,
            review_pass.label,
            f"marks sum to a pre-total of {totals.pre}, but the source document "
            f"states {review_pass.expected_pre_total}",
        )
    if (
        review_pass.expected_post_total is not None
        and totals.post != review_pass.expected_post_total
    ):
        raise ReviewConsistencyError(
            review.slug,
            review_pass.label,
            f"marks sum to a post-total of {totals.post}, but the source document "
            f"states {review_pass.expected_post_total}",
        )
    return totals


def _tidy(text: str) -> str:
    """Collapse a TOML multi-line string into clean Markdown prose."""
    return text.strip("\n").strip()


def _table_cell(text: str) -> str:
    """Escape a value so it survives being placed in a Markdown table cell."""
    return text.replace("|", "\\|").replace("\n", " ")


def render_rubric_markdown(rubric: Rubric) -> str:
    """Render one rubric as a standalone Markdown document."""
    lines = [f"# {rubric.title} rubric", "", _tidy(rubric.purpose), ""]
    lines += ["## How to run it", "", _tidy(rubric.method), ""]

    groups = _ordered_groups(rubric)
    for group in groups:
        criteria = [c for c in rubric.criterion if c.group == group]
        if group:
            lines += [f"## {group.title()}", ""]
        else:
            lines += ["## Criteria", ""]
        header = "5" if rubric.scale == "score" else "a pass"
        lines += [f'| # | Criterion | What "{header}" means |', "|---|---|---|"]
        for criterion in criteria:
            lines.append(
                f"| {criterion.id} | {_table_cell(criterion.title)} "
                f"| {_table_cell(criterion.best)} |"
            )
        lines.append("")

    if rubric.catches:
        lines += ["## Defects this rubric has actually caught", ""]
        lines += [f"- {_tidy(item)}" for item in rubric.catches]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _ordered_groups(rubric: Rubric) -> list[str]:
    """List the rubric's groups in first-appearance order, preserving ungrouped."""
    groups: list[str] = []
    for criterion in rubric.criterion:
        if criterion.group not in groups:
            groups.append(criterion.group)
    return groups


def render_review_markdown(review: Review, rubrics: dict[str, Rubric]) -> str:
    """Render a filled-in review as a standalone Markdown document."""
    lines = [f"# {review.title} -- rubric review", "", f"*{_tidy(review.tagline)}*", ""]
    lines += [f"Review concluded {review.date}.", "", _tidy(review.context), ""]

    lines += ["## Scores at a glance", "", "| Round | Pass | Result |", "|---|---|---|"]
    for review_pass in review.pass_:
        rubric = _lookup_rubric(rubrics, review_pass.rubric)
        totals = check_pass(review, review_pass, rubric)
        lines.append(
            f"| {_table_cell(review_pass.round)} | {_table_cell(review_pass.label)} "
            f"| {_summarize(rubric, totals)} |"
        )
    lines.append("")

    if review.evidence_note:
        lines += [
            "> **On the evidence.** "
            + _tidy(review.evidence_note).replace("\n", "\n> "),
            "",
        ]

    for review_pass in review.pass_:
        rubric = _lookup_rubric(rubrics, review_pass.rubric)
        totals = check_pass(review, review_pass, rubric)
        lines += _render_pass_markdown(review_pass, rubric, totals)

    lines += ["## Verdict", "", _tidy(review.verdict), ""]
    return "\n".join(lines).rstrip() + "\n"


def _summarize(rubric: Rubric, totals: PassTotals) -> str:
    """One-line result for a pass, computed from its marks."""
    match rubric.scale:
        case "score":
            return f"{totals.pre}/{totals.maximum} to {totals.post}/{totals.maximum}"
        case "verdict":
            flagged = f", {totals.flagged} flagged" if totals.flagged else ""
            return f"{totals.passed} passed{flagged}"


def _render_pass_markdown(
    review_pass: ReviewPass, rubric: Rubric, totals: PassTotals
) -> list[str]:
    """Render one pass: its premise, its marks table, findings, notes, strengths."""
    lines = [f"## {review_pass.label} -- {review_pass.round}", ""]
    lines += [_tidy(review_pass.premise), ""]

    match rubric.scale:
        case "score":
            lines += [
                "| # | Criterion | Rubric | Pre | Post |",
                "|---|---|---|---:|---:|",
            ]
            for score in review_pass.score:
                lines.append(
                    f"| {score.id} | {_table_cell(score.title)}"
                    f"{_note_suffix(score)} | {score.maps_to or '--'} "
                    f"| {score.pre} | {score.post} |"
                )
            lines.append(
                f"| | **Total** | | **{totals.pre}/{totals.maximum}** "
                f"| **{totals.post}/{totals.maximum}** |"
            )
        case "verdict":
            lines += ["| # | Criterion | Rubric | Result |", "|---|---|---|---|"]
            for score in review_pass.score:
                assert score.verdict is not None
                lines.append(
                    f"| {score.id} | {_table_cell(score.title)}"
                    f"{_note_suffix(score)} | {score.maps_to or '--'} "
                    f"| {score.verdict.upper()} |"
                )
            lines.append(
                f"| | **Total** | | **{totals.passed} passed, "
                f"{totals.flagged} flagged** |"
            )
    lines.append("")

    for finding in review_pass.finding:
        cited = ", ".join(finding.criteria)
        lines += [
            f"### {finding.id} -- {finding.title}",
            "",
            f"*{finding.status.upper()} | criteria {cited}*",
            "",
            _tidy(finding.detail),
            "",
        ]
        if finding.evidence:
            lines += [f"**Checked against:** {_tidy(finding.evidence)}", ""]

    for note in review_pass.note:
        lines += [f"### {note.title}", "", _tidy(note.text), ""]

    if review_pass.strength:
        lines += ["### Confirmed strengths", ""]
        lines += [f"- {_tidy(item.text)}" for item in review_pass.strength]
        lines.append("")
    return lines


def _note_suffix(score: Score) -> str:
    """Append a score's one-line justification to its table cell, if it has one."""
    return f" *({_table_cell(score.note)})*" if score.note else ""


def _lookup_rubric(rubrics: dict[str, Rubric], name: str) -> Rubric:
    """Resolve a rubric by name, raising a clear error when it is unknown."""
    if name not in rubrics:
        raise RubricNotFoundError(name, list(rubrics))
    return rubrics[name]


_HTML_STYLE = """
:root { color-scheme: light dark; --fg: #16181d; --muted: #5c6370; --bg: #ffffff;
  --panel: #f6f7f9; --line: #e3e6ea; --accent: #1c5fd6; }
@media (prefers-color-scheme: dark) { :root { --fg: #e6e8ec; --muted: #9aa1ad;
  --bg: #14161a; --panel: #1c1f25; --line: #2b2f37; --accent: #74a4ff; } }
* { box-sizing: border-box; }
body { margin: 0; padding: 3rem 1.25rem 6rem; background: var(--bg); color: var(--fg);
  font: 16px/1.65 ui-sans-serif, -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 54rem; margin: 0 auto; }
h1 { font-size: 2.1rem; line-height: 1.2; letter-spacing: -0.02em; margin: 0 0 0.5rem; }
h2 { font-size: 1.35rem; margin: 3rem 0 0.75rem; padding-top: 1.25rem;
  border-top: 1px solid var(--line); letter-spacing: -0.01em; }
h3 { font-size: 1.05rem; margin: 2rem 0 0.5rem; }
p, li { color: var(--fg); }
table { width: 100%; border-collapse: collapse; margin: 1.25rem 0; font-size: 0.92rem; }
th, td { text-align: left; padding: 0.5rem 0.6rem; border-bottom: 1px solid var(--line);
  vertical-align: top; }
th { color: var(--muted); font-weight: 600; font-size: 0.8rem;
  text-transform: uppercase; letter-spacing: 0.04em; }
td:nth-child(n+4), th:nth-child(n+4) { text-align: right; white-space: nowrap; }
tr:last-child td { border-bottom: none; }
td strong { font-weight: 600; }
blockquote { margin: 1.5rem 0; padding: 0.85rem 1.1rem; background: var(--panel);
  border-left: 3px solid var(--accent); border-radius: 0 6px 6px 0; }
blockquote p { margin: 0.35rem 0; color: var(--muted); }
code { background: var(--panel); padding: 0.1em 0.35em; border-radius: 4px;
  font-size: 0.9em; }
a { color: var(--accent); }
.lede { font-size: 1.1rem; color: var(--muted); margin: 0 0 2rem; }
@media (max-width: 40rem) { body { padding: 2rem 1rem 4rem; } table { font-size: 0.85rem; } }
"""


def render_html(title: str, markdown_text: str) -> str:
    """Wrap rendered Markdown in a self-contained, themed HTML document.

    Self-contained is a requirement, not a nicety: these documents are published
    and read straight off disk, so there are no external stylesheets or scripts
    to fail to load (or to phone home).

    The typographer is on so the ASCII `--` the source files are written in comes
    out as a real dash on the page, without the sources themselves carrying
    non-ASCII punctuation.
    """
    renderer = MarkdownIt("commonmark", {"html": False, "typographer": True})
    body = (
        renderer.enable("table")
        .enable("replacements")
        .enable("smartquotes")
        .render(markdown_text)
    )
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n"
        f"<style>{_HTML_STYLE}</style>\n"
        "</head>\n<body>\n<main>\n"
        f"{body}"
        "</main>\n</body>\n</html>\n"
    )


def build_documents(skill_dir: Path) -> dict[str, str]:
    """Render every rubric and review under `skill_dir` to output-relative text.

    Returns a mapping of output filename to file contents, so `render` and
    `check` share one code path and cannot drift apart.
    """
    rubric_paths = sorted((skill_dir / _RUBRICS_DIRNAME).glob("*.toml"))
    review_paths = sorted((skill_dir / _REVIEWS_DIRNAME).glob("*.toml"))
    if not rubric_paths:
        raise DocumentParseError(skill_dir / _RUBRICS_DIRNAME, "contains no rubrics")

    rubrics = {path.stem: load_rubric(path) for path in rubric_paths}
    documents: dict[str, str] = {}
    for name, rubric in rubrics.items():
        markdown_text = render_rubric_markdown(rubric)
        documents[f"rubric-{name}.md"] = markdown_text
        documents[f"rubric-{name}.html"] = render_html(
            f"{rubric.title} rubric", markdown_text
        )
    for path in review_paths:
        review = load_review(path)
        markdown_text = render_review_markdown(review, rubrics)
        documents[f"review-{review.slug}.md"] = markdown_text
        documents[f"review-{review.slug}.html"] = render_html(
            f"{review.title} -- rubric review", markdown_text
        )
    return documents


def write_documents(documents: dict[str, str], out_dir: Path) -> list[Path]:
    """Write every rendered document, returning the paths written."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, text in sorted(documents.items()):
        path = out_dir / name
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


def find_stale_documents(documents: dict[str, str], out_dir: Path) -> list[Path]:
    """List committed documents that are missing or no longer match their source."""
    stale: list[Path] = []
    for name, text in sorted(documents.items()):
        path = out_dir / name
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            stale.append(path)
    return stale
