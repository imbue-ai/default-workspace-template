# Auditing a creation with no marker

A marker says a harden pass covered a creation, and at which commit. A
workspace from before markers existed has none, and neither does one rebuilt
from its synced history. The briefing's `creations_to_audit` are the unmarked
creations whose earlier passes left something to judge them by. Each carries
its `evidence`:

- `closed_tickets`: closed pass tickets that name it (`crystallize <name>`,
  `update ... <type>:<name>`, `heal ...`);
- `done_reports`: the reports of passes whose task named it and whose worker
  reported `done`;
- `merges`: merges of a harden worker's branch (`mngr/crystallize-...`,
  `mngr/update-...`, `mngr/heal-...`) that changed its files, newest first,
  each with its `commit`.

Judge each creation on its own. The question is whether a harden pass
reasonably ran to its end on it, not whether its tests are good.

## It was hardened

A pass reasonably ran when a merge of a harden branch changed the creation
**and** something says that pass finished: a done report, or a closed ticket
for it. A merge with neither is enough when its commits added tests to the
creation (`git show --stat <commit>` shows test files under its directory).

Write its marker at that merge. With several, use the newest that qualifies:

```bash
uv run --no-sync app-manifest mark-hardened <type>:<name> --operation audit --commit <merge commit>
```

The marker is kept under `data/`: there is nothing to commit. Whatever changed
after that merge is now what the creation owes a pass for, and `caretaker
next-pass` picks it up on its own. A marker put back is not news: the user was
told of that pass when it ran, so leave it out of your summary.

## It was not

Everything else: a ticket that was closed with nothing merged, a done report
whose branch never landed, a pass that was called off. Queue the creation for
a pass, and it is not audited again:

```bash
uv run --no-sync caretaker audited <type>:<name>
```

When you cannot tell, it was not: a second pass over a hardened creation costs
some usage, and a creation wrongly marked is never checked at all.

A creation with no evidence at all is not in the list: it was never hardened,
and is queued already.
