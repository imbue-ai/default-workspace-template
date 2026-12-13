# The step-1 profile script

One script of at most 60 lines that reads records from the smallest batch and
the one adjacent to it (nothing else, ever) and prints, per source and only for
the fields step 1 gave a role:

- **identity**: for each candidate, distinct values against records, and how
  many values repeat *within* one batch (then it is not an identity; a repeat
  only across the two batches is a re-export); for the chosen identity, how
  many recur across the two batches and how often their version field ties;
- **group-by fields**: distinct values, null rate, and how many distinct values
  collapse when case-folded and stripped of punctuation (spelling variants
  fragment every chart);
- **date and timestamp fields**: null rate, unparseable count, min and max, and
  how many parse but fall outside a plausible range (a 12-digit "epoch seconds"
  stretches a timeline by centuries);
- **numbers and pass-through fields**: the value types seen (an int where a
  string is declared);
- **cross-references**: how many extracted values resolve to a known identity
  of the target;
- **per batch**: record count, unreadable files, and the version-date range.

Run it once. Its output, verbatim, is the "Data notes" section of the README.
Do not extend the script afterwards; if a number looks impossible, re-run it on
a different small batch.

These are findings for the consumer, not fixes for the tool: store and export
raw values. Grouping normalization, axis clamping and null bucketing belong to
the rendering layer, and the Data notes are how the viewer team learns they are
needed. Skip what the consumer never touches: the long-tail field inventory,
body-text statistics, whether directory names agree with records (never derive
data from paths, then it cannot matter). Do not write that tied copies differ
unless your script says their versions differ.
