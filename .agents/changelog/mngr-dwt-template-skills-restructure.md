`use-template` and `update-installed-template` are restructured: each SKILL.md is a step list under 14 KB that passes every skill check, with no exemption. `use-template` went from 23.2 KB to 10.3 KB.

The merge procedure both skills followed (fetch, trial merge, review, the apps the merge brought, landing, and installing what a template declares) is now one shared reference, `.agents/shared/references/merging-a-template.md`. It replaces `use-template`'s inline copy and `update-installed-template`'s `apps-in-the-merge.md`. `use-template` gained references for reading the manifest and for templates in the older format. The latchkey permission request and the private-repository fetch point at the `connect-external-service` skill's latchkey guide. `update-installed-template` now identifies the version before its trust gate, which names that version. The descriptions keep every trigger and add `/use-template`.

A template whose title or description holds a character outside ASCII (an accent, an emoji) can be published: the assembly used to escape it in a way the two halves of the manifest read back differently, which failed the publish.

A template title holding a quote, an ampersand or a `<` no longer breaks the placeholder thumbnail's SVG or the README's hero image tag: the assembly escapes it in both.
