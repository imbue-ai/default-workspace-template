# Renaming an app's or service's folder

A new `display_name` alone leaves the folder as it is: that is "Renaming an
app" in `.agents/shared/references/apps/manifest.md`. This is for renaming the
package itself, `system/apps/<package>/` or `system/services/<package>/`.

Move its harden marker with it, when it has one:

```bash
mv data/.state/hardening/<app|service>/<old folder>.json data/.state/hardening/<app|service>/<new folder>.json
```

The marker records the commit a harden pass last covered the creation at, and
it is found by the folder's name. Left under the old name it no longer counts:
the next harden pass covers the whole app or service again, instead of only
what changed since that pass, which is the rename.
