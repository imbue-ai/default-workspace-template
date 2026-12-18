# Writing a template's README

The published repo's `README.md` is its landing page: the first thing a person
sees on github.com, and what convinces them to boot it. The assembly generates
its structure; this is what goes in its FILL-IN blocks. The lead shows it to
the user; you never do.

## Contents

- The order, and why
- Ideas are not Requirements

## The order, and why

1. **A hero graphic.** Already wired up: the README embeds `template.svg`, the
   bespoke thumbnail you design.
2. **The "Open in Imbue Studio" call-to-action.** Generated, not written by
   hand: a large centered button plus a one-line copyable fallback beneath it,
   nothing else. The button points at the Studio trampoline page
   (`https://studio.imbue.com/open?git_url=...`), never a bare
   `imbue-studio://` link, which GitHub renders dead. Both carry the
   `MINDS_TEMPLATE_REPO_URL` placeholder until the repo exists and the lead
   fills in the real owner and repo: do not fill it in yourself and do not
   remove it.
3. **Why you care.** One or two plain sentences on the problem it solves: why
   someone would want it, not how it is built.
4. **How to use it.** How someone actually uses the thing once it is running:
   the commands, endpoints, screens or workflow it exposes. This is the heart
   of the page, so give it the room it needs, but default to concise: a short
   list or a couple of worked examples beats a wall of prose.
5. **Ideas for making it yours.** Three to five concrete changes someone could
   make after adopting it ("point it at a different channel", "swap the daily
   digest for a weekly summary", "add a second source alongside Slack"). This
   section turns a reader into an adopter: it shows the thing is a starting
   point rather than a finished artefact.
6. **Anything else the app needs.** Screenshots with captions, config,
   security notes, architecture: as much or as little as it warrants.

## Ideas are not Requirements

The manifest's `Requirements` section is the must-decide list: what is stubbed
or hardcoded and has to be resolved before the thing is really the adopter's.
Ideas are optional invitations: things that already work but could be taken
somewhere else. Keep them distinct and never repeat an item across the two. A
reader who cannot tell "you must fix this" from "you could try this" reads the
whole page as a list of defects.
