---
name: rubric-review
description: Review something you just built against written rubrics for product, design, marketing, and engineering, and publish the result as a verifiable scored document. Use when you have finished an app, page, or feature and want a real critique with evidence rather than a self-congratulatory summary -- or when a review's scores need to be reproducible instead of asserted.
metadata:
  author: bowei
---

# Reviewing what you built, against a rubric

Most self-review is worthless because it stops at the first thing it finds and
then congratulates itself. A written rubric fixes that in one specific way: it
makes you keep going after the obvious defects are fixed, and it makes you score
the criterion you would rather skip.

Five rubrics live in `rubrics/`, distilled from a real four-day build. They are
product-agnostic -- run them against any app, page, or piece of copy. `design-2` is the
companion to `design`, not a replacement: it grades the product as encountered rather than
as rendered, and a mark there is gated on the check being attempted and able to fail.

| Rubric | Answers |
|---|---|
| `product.toml` | Does it solve the job the user actually has? |
| `design.toml` | Does it look intentional and stay legible everywhere? |
| `marketing.toml` | Does the pitch sell the product that exists? |
| `design-2.toml` | Was the product actually *met* -- read, operated, and given awkward inputs? |
| `engineering.toml` | Is it tested, safe, and free of evasions? |

**The one that matters most is `P0`, positioning fit.** It is the criterion
easiest to score highly by accident, because you validate it against the product
you decided to build rather than the job the user has. In the worked example,
every other product criterion scored well for an entire round while P0 was
quietly failing -- the build was a competent answer to the wrong question. Score
P0 against the user's own words, before you polish anything.

## The loop

1. **State the job first, in the user's words.** Write it down before you look
   at the product. Everything downstream is scored against this sentence, so
   getting it from the user rather than inferring it is the whole game.
2. **Exercise the real thing the way a user would.** Drive it in a real
   browser; click every control. Do not score from source code. Prefer an
   isolated data directory or a throwaway instance, so the review never touches
   live data.
3. **Score every criterion, and note the concrete evidence** -- a screenshot, a
   test, a specific line. A criterion may legitimately score full marks on the
   first pass; record that as an honest no-change outcome rather than inventing
   a fix to look thorough.
4. **Fix what falls short, in the spirit of the criterion** -- not in a way that
   games the score. If the honest hero screenshot undercuts the pitch, fix the
   product, not the screenshot.
5. **Re-score, and keep the before-and-after evidence.**

Run one rubric per pass. When the product's direction changes, re-run all of
them from scratch rather than patching the old scores: a repositioning is a
rewrite, not a tweak.

## Running it

A review lives in `reviews/<slug>.toml` -- the marks, the findings, and the
prose, as data. `python/rubric_review_skill/render_review.py` turns that into Markdown and a
self-contained HTML page in `docs/`.

```bash
uv run --no-sync .agents/skills/rubric-review/python/rubric_review_skill/render_review.py render   # write docs/ from rubrics/ and reviews/
uv run --no-sync .agents/skills/rubric-review/python/rubric_review_skill/render_review.py check    # fail if docs/ is stale
```

## What comes out

Two files per input, in `docs/`: a Markdown document and a standalone HTML page
that needs no server, no network, and no stylesheet. Both are generated -- never
hand-edited -- so the only thing you maintain is the TOML.

Each rubric renders to a reference page: its criteria, what a top mark means for
each, and the defects it has actually caught. Each review renders to a scored
document with:

- **a scores-at-a-glance table**, one row per pass, each showing the movement
  from the marks before your fixes to the marks after;
- **a marks table per pass**, with every criterion, the reusable rubric
  criterion it maps to, and both marks -- so a reader can see which criteria
  carried the score and which were already fine;
- **a section per finding**, naming the criteria it belongs to, what was wrong,
  what was done, and what it was checked against;
- **totals that were added up from the marks**, not typed in.

Expect the numbers to be unflattering when the review is honest. A pass that
opens at full marks and closes at full marks is a legitimate outcome; so is a
score that drops when the product's job is restated.

## Why the output is checkable

Rendering is a validation gate, not formatting:

- **Totals are computed from the marks, never typed.** A pass may also declare
  `expected_pre_total` / `expected_post_total`, the figures the original
  document stated, and the render fails if the arithmetic disagrees. This is how
  a review transcribed from an older write-up proves it was copied faithfully --
  and it caught two real arithmetic errors in the worked example.
- **Every `maps_to` must resolve** to a criterion that exists in the named
  rubric, so an app-specific criterion cannot drift away from the reusable one
  it claims to implement.
- **Every finding must cite criteria** that the same pass actually scored.
- **A scored rubric demands numeric marks; a verdict rubric demands pass/flag.**
  Never a mix.
- **`check` re-renders and diffs against what is committed**, so a reader who
  distrusts the write-up can reproduce it byte for byte.

## Sample output

`reviews/shared-apps.toml` and its rendered result in `docs/` are here to show
you the shape of a filled-in review, not because the app it reviews matters. It
is a real review of a real product across two rounds and nine passes -- long
enough that you can see what a thorough pass costs and what a thin one looks
like beside it.

The part worth copying is what it does when the news is bad: the product scored
45/50 in round one, the direction was then corrected, and the same product
scored **34/50** against the job it actually had. Both numbers are published.

## Evidence and privacy

Screenshots of a real product usually contain the author's account details,
hostnames, and data. Decide what is publishable **before** you cite it. In the
worked example the evidence filenames are kept but the images are not published,
and the document says so plainly rather than leaving a reader to wonder. Where a
marketing shot uses fixture data, disclose it in the review -- never pass demo
data off as real.
