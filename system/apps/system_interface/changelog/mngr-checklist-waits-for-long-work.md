The onboarding checklist now comes up by itself once the agent has been working for 15 seconds without a break, in place of the moment the user sends their first real message, so it arrives while they wait on a longer task. 15 seconds is a first value and may be tuned. A reply that finishes sooner brings nothing up, and the next one waits again from the start: a workspace whose replies all finish in under 15 seconds never gets the checklist by itself, and reaches it from its desktop shortcut, the launcher, or the tour's end.

The show-around tour still begins at once when the first conversation ended on "See what Studio can do", even when that word arrives while the checklist's wait is under way, and a paused tour still resumes as soon as the agent works again.

The shell's `tour_start_ms` query parameter, which now sets only the checklist's wait, is renamed `checklist_wait_ms`.
