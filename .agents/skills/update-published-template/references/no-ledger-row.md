# Updating a template the ledger does not record

The slug has no heading in `docs/VERSION_HISTORY.md`'s `## Templates`: the
template was published from another workspace, before the ledger recorded
publishes, or the ledger was lost. Do not guess.

1. Ask the user for the published repo's URL, and confirm the slug.
2. There is no recorded source commit, so Step 3's forward diff cannot be
   computed. Fetch the published tip (Step 2) and treat its recipe as the whole
   scope: ask the user which of the recipe's current paths they want refreshed,
   and use those as the delta (`M` lines, `A` for a new path).
3. Say plainly at the scope gate that without a recorded anchor you cannot show
   a precise "since v<n>" change, only the current state of the recipe's paths.
4. Take `n` from the tip's manifest (`version:` in `template.md`, or in an
   older-format tip's `inspiration-<slug>.md`). Step 10 then needs
   `--version <n+1>`.
