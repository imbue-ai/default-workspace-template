Fixes from reviewing the template-family stack:

- A template whose title or description holds a character outside ASCII (an accent, an emoji) can be published again. The assembly escaped such a character in a way the two halves of the manifest read back differently, which failed the publish.

- A template title holding a quote, an ampersand or a `<` no longer breaks the placeholder thumbnail's SVG or the README's hero image tag: the assembly escapes it in both.

- An update checks the shared files every published skill follows, including skills the update brings in and those of a template in the older format. It reads a delta path git quoted, and refuses one the worker's checkout lacks rather than dropping it.

- Adopting a template: the trial merge lives under `/var/tmp`, and `land` and `discard` act only on a worktree a trial made. The review reports renamed files, files whose type changed, and shared files present in neither tree. It compares retired names against the merged tree, and says when the template's manifest does not parse.

- The publish assembly stages its copy under `/var/tmp`, lets a failing git step's own message through, and rewrites `[base]` in a hand-edited `template.toml` without disturbing the rest.
