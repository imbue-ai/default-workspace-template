# An adopted template in the older format

A root with slug-named `inspiration-<slug>.md` manifests and no
`template.toml` holds a template adopted in the older manifest format (v1).
This skill pulls a newer version of it all the same:

- A repo in the older format can hold several slug-named manifests: confirm
  with the user which template they mean.
- It records no `[origin]`, so the repo URL comes from
  `docs/VERSION_HISTORY.md`'s `## Adopted templates` or from the user.
- It declares no environment, so Step 4 does nothing for it.
- Its publisher's next version is written in the current format, so the
  update may bring a `template.toml` where there was none. The "Adaptation
  history" entry goes in the manifest the merge leaves at the root.

CLEANUP: remove once no workspace holds a template adopted in the older
format.
