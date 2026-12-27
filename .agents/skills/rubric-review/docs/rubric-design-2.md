# Design, encountered rubric

Whether the product survives being met: read line by line as a reader, operated
control by control as a user, and given the content and widths nobody chose for it.
This rubric exists beside `design` because that one can be marked well by looking at
render, and looking confirms what the author already believes.

## How to run it

**Three rules do most of the work.**

1. *Engage as a reader, not as the author.* The author asks "does this render?". The
   reader asks "what does this say, and do I want it said that way?". Every criterion is
   phrased from the reader's side of the glass.
2. *Every check must be able to fail.* State the failure condition before running the
   check, and record the result either way. Evidence that could not have failed is not
   evidence. A screenshot on its own cannot carry a mark for anything that is a
   measurement or a reading.
3. *Inputs are derived, not inherited.* Coverage comes from the surface of the product,
   not from a previous review's list. For each axis, derive the set of cases the product
   itself makes possible and say how you derived it. If a pass copies widths or content
   cases out of this document, it has done the wrong thing.

**Three stages, in order, each finished before any mark is written.**

- *Cold read.* Open the product with no notes. Before interacting, transcribe what it
  says in the order you meet it, as plain sentences, and mark what caught your eye
  first. Then ask whether the three loudest things are the three that most need saying.
  The transcript is the artefact; impressions from memory are not.
- *Encounter.* Operate every interactive element in the order a person meets it - type
  into fields, choose real values, press the keys, open and close everything, use it
  one-handed at the narrowest width the product claims. Record four columns per element:
  what I did, what the screen then said, what failure would have looked like, what I
  saw. An element never operated is unverified, not passing.
- *Assault.* Render against inputs nobody chose. Derive each set: *widths* from the
  narrowest and widest the product claims plus one either side of every breakpoint it
  declares or implies plus one inside any range where two regions compete for space;
  *content* from every free-text field at the maximum it accepts and with a run that has
  no break opportunity, plus one record per shape the data model allows (empty, minimal,
  maximal children, many items, non-Latin, right-to-left, emoji, embedded markup);
  *states* from every state the product can be in. The fixture and the measured values
  are the artefacts.

**Marks are read off what happened, not off how it looks.**

| Mark | Meaning |
| ---: | --- |
| 0 | Not attempted. No check was run. Scored 0 regardless of appearance. |
| 1 | Attempted; several defects found, all still open. |
| 2 | Attempted; a defect found and still open. A criterion cannot go above this while a defect under it is open. |
| 3 | Attempted; the defects found were fixed, with evidence. |
| 4 | Attempted; the named failure condition was exercised and did not occur. |
| 5 | Attempted; it survived, and the reason it survives is written down for the next person. |

Findings become work, not numbers: each is closed with evidence or deferred with a reason
and a cost. A pass reports marks earned, attempts made, and criteria marked not applicable
(with a written reason). A pass that opens low and closes high on artefacts is the good
pass. A pass at maximum on its first run is a pass that chose its own evidence.

**What does not count as evidence:** a screenshot alone for a measurement or a reading;
"I looked and it seemed fine"; only the paths the author wrote; only the data the product
already holds; a mark earned before the check was run; a defect noticed, marked and left
open.

## Criteria

| # | Criterion | What "5" means |
|---|---|---|
| P1 | The cold read | *Asks:* does the first minute say the right things in the right order? *Artefact:* the Stage-1 transcript written before any interaction, plus the three things that caught your eye first. *Fails when:* the most prominent thing is an instruction, a restatement of something else on screen, a number the reader cannot use yet, or a claim that is untrue without context.  |
| P2 | Every control, operated | *Asks:* does every control do something visible, and does the screen say what happened? *Artefact:* the four-column encounter table, one row per interactive element, with the failure condition written in its column before the check. *Fails when:* an element has no row, a result was not read back, a control changes the screen without saying so, or two controls appear to do the same thing.  |
| P3 | Items read as sentences | *Asks:* can a person read the list straight through and understand each item on its own? *Artefact:* ten items transcribed as sentences, chosen across the collection rather than from the top, with a note on whether any two are indistinguishable. *Fails when:* an item restates its own title, omits the fact that tells it apart from its neighbours, prints an internal identifier where a name belongs, or duplicates a neighbour to the eye.  |
| P4 | Content extremes | *Asks:* does the layout survive every shape of content the product can hold? *Artefact:* the derived fixture, and one line per case saying rendered cleanly, clipped, overlapped, or widened the page. *Fails when:* anything is clipped, overlaps, or widens the page - and equally when the fixture was never built.  |
| P5 | Width without a floor | *Asks:* is the layout deliberate at every width the product will meet, and does it ever hide a minimum? *Artefact:* one line per derived width: scroll width against client width, the layout in use, and whether every region keeps a usable measure. *Fails when:* the document scrolls sideways, a breakpoint leaves a region fighting for space, or a constraint inherited from a scaffold sets a floor nobody chose.  |
| P6 | The screen tells the truth | *Asks:* does everything printed agree with what is on screen, and can every distinction be made without colour? *Artefact:* each count, label and status read back beside the data it describes, at two different filter states, plus what an assistive technology is told for one item of each state. *Fails when:* a number describes a different set than the one beneath it, two parts of the screen count different things, or a state exists only as a hue.  |
| P7 | Someone else read it | *Asks:* does a person who did not build it reach the same understanding, and what do they complain about first? *Artefact:* a non-author reader's cold read and their first five complaints, quoted word for word, with their role named. *Fails when:* the only reader is the author, or their complaints are paraphrased, softened, or answered in the same document.  |
| P8 | Findings became work | *Asks:* did everything found turn into something that happened? *Artefact:* the finding list, each item closed with evidence or deferred with a reason and a cost, beside a marks table with no capped criterion marked above its cap. *Fails when:* a finding exists only as a score deduction, a known defect sits under a high mark, or a deferral carries no reason.  |
| P9 | Interruption and motion | *Asks:* does anything move, shift, steal focus or reflow without earning it? *Artefact:* a note for each animation and state change, and what a reduced-motion or reduced-attention user sees instead. *Fails when:* the layout shifts under the pointer or thumb, something loops unprompted, a preference is ignored, or a refresh rearranges the collection beneath the reader.  |
| P10 | The scaffold's decisions | *Asks:* is every inherited constraint one the product wants? *Artefact:* the list of constraints that arrived with the scaffold rather than from a decision - a minimum width, a fixed maximum, a default type size, an overflow rule - each marked kept with a reason or removed. *Fails when:* a default is still in place and the pass cannot say why it is there.  |

## Defects this rubric has actually caught

- A review that rendered only the product's own data, so content-driven failures were invisible by construction.
- Seven separate controls never operated, including the one whose panel was broken.
- A page carrying a hidden minimum width that made a narrow viewport scale the whole layout down instead of reflowing.
- Defects noticed, marked 4, and left in place while the score moved on.
- Feedback given as a score rather than as a list, so the person could not tell which complaint had been dealt with.
