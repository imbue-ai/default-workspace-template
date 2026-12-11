# Cost gate for metered batch steps

A metered batch step is one whose real processing method is a *metered*
automated call (an LLM completion, a paid API), as opposed to you doing it
in-context.

Measure its cost and runtime on the small sample and report an extrapolation to
the full set before scaling ("classifying 5 items took 12s and cost $0.013 --
extrapolated to 150 items, ~$0.40 and ~6 min"). Only scale after a thumbs-up.

Apply this by default to any metered batch step, whether it comes up on the
first fetch or later in a surface -- don't pre-judge whether it's "long enough"
to need this.

Estimate the use the user asked for: the run they requested, or one use of the
thing they asked you to build. Leave out a schedule or a refresh rate nobody
asked for. Ask once you have the measured number, as one question, and never
tell the user beforehand that a cost question may come.

## Where the estimate comes from

- **A result with no web view.** You measure the step on the sample yourself,
  and ask before you process the full set.
- **An app.** The worker building the real app measures it: it builds
  everything, runs the metered step on the sample only, and sends you its
  estimate in a report that does not stop it. Ask the user at once, even
  while they are looking at the sketch. Until they answer, the app stays on
  the sketch, and the full run happens on their yes.
- **A harden pass** over something with a metered step. The worker's outline
  carries the estimate, and it is the one outline you do *not* answer
  yourself: a metered pipeline is a spend the user is signing up for, so give
  them the estimate and get their approval first.
