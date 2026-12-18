The skill catalog is smaller, so it stays within Claude Code's listing budget with room to spare.

- The skills only a caller runs (`caretaker`, `handoff-summary`, `first-run-onboarding`, `harden-worker`) have one-line descriptions, and the descriptions of `assist`, `connect-external-service`, `github-sync`, `migrate-workspace`, `update-app`, `manage-routines`, `crystallize-creation`, `use-ai-integration` and `manage-desktop` drop the lists of what they cover and keep their triggers.

- The `devices` skill is now the shared reference `.agents/shared/references/devices.md`, which `file-sharing`, `run-on-users-computer` and `connect-external-service`'s latchkey reference send their agent to; a creation that invoked the `devices` skill should read that file instead.
