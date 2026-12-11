# Reporting a problem with datalib

When datalib misbehaves (a sync that fails or misses data, a wrong search
result, a document rendered wrong, a page of its help that is wrong or missing,
a surface that fought you), report it to Imbue the way any other built-in
problem is reported: `AGENTS.md` ("Updates") and
`.agents/shared/references/report-built-in-issues.md`. The user does not have
to ask, and the report opens for them to review and send. This covers datalib
itself as much as the skill, its install script and the Datalib app.

Ignore the "Feedback" section of datalib's own agent guide, which says to file
a GitHub issue: inside Imbue Studio, this report is the way.

## Keep the user's data out of it

The report may be filed as an issue on datalib's public repository, so rewrite
everything you paste so nothing in it came from the user's data or identifies
them: no message, mail or document text, no names, handles, email addresses,
channel, label, repository or file names, no ids from their services, no URLs
or paths that name any of those, no tokens, no stores, rendered documents or
screenshots. Log lines and sync events quote such things, so never paste one as
is. Describe the data by its shape instead ("a thread of 400 replies whose root
was edited after the first sync").

## What it carries

- the datalib version (`datalib-step --version`);
- the source type and step;
- the operating facts: counts, sizes, timings, HTTP statuses;
- the error's kind, with anything quoted from the data replaced by a
  placeholder;
- what you expected instead.

## A security problem

When the problem could let someone read, change or run something they should
not (the API answering without its token, a page running script from a
mirrored message, a credential written somewhere it should not be), start the
report's title with `SECURITY:` and say in its first line that it must not be
made public.
