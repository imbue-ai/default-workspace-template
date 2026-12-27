# Engineering rubric

Code quality, tests, and safety for the work this round added. Every criterion
is a pass or a flag -- there is no partial credit for a suite that nearly runs.

## How to run it

Iterate with the relevant tests for speed, then run the full suite once at the
end **without** any coverage-skip flags. Run the *real* commands and record the
numbers: the exact command, and the passed/failed counts.

## Criteria

| # | Criterion | What "a pass" means |
|---|---|---|
| EN1 | New logic has unit tests | Every new pure or business function is covered. |
| EN2 | Behaviour verified end to end | The feature is driven in real usage (browser or CLI), not just unit-tested. |
| EN3 | Full suite passes | The whole project suite is green, **without** coverage-skip flags. |
| EN4 | Lint and quality gates clean | Ratchets and linters pass; no new violations. |
| EN5 | Input validation | Untrusted input is validated; the API returns correct 4xx codes. |
| EN6 | Reuse, no duplication | Shared helpers over copy-paste; new paths mirror existing ones. |
| EN7 | Data safety | Tests and demos never mutate live data; paths are env-overridable so a throwaway instance can run on a copy. |
| EN8 | Sibling consistency | Anything that mirrors this (a preview, a doc, a second app) is updated too. |
| EN9 | No evasions | No flaky tests left, no ratchet dodges, no type-system escape hatches. |

## Defects this rubric has actually caught

- A new capability (tags, edit) added without tests -- add normalize, add, and update-in-place cases including the missing-id and bad-input paths.
- Rendering demo or marketing states by pointing env-overridable file paths at a fixture directory, so the live shared state is never touched (EN7).
- A sibling creation drifting: a preview app's embedded copy going stale after the real copy changed (EN8).
