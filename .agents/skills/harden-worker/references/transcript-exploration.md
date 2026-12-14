# Exploring the lead's transcript

Your task body describes something that happened in the lead's session --
an incident, a turn of work, or a design conversation -- and anchors it
with verbatim quotes under `## Anchors`. Use those quotes to find the real
turns.

`$LEAD_AGENT_ID` comes from the task frontmatter (parsed per
`.agents/shared/references/worker-reporting.md`); it is the agent that dispatched
you, which `mngr transcript` takes directly and which a rename of the lead's chat
does not change. A task file from a launcher that predates it has only
`$LEAD_AGENT`, which then names that agent. If the anchors are not there, they
predate a switch to another account that handed the lead's chat to that agent:
the chat's earlier agents are `$LEAD_AGENT` (its first) and those
`mngr list --include "labels.chat_id == \"$LEAD_AGENT\""` lists. To explore:

1. Run `mngr transcript "${LEAD_AGENT_ID:-$LEAD_AGENT}" --role user --role agent` to read
   the conversation with tool output stripped, and search it for the
   anchor quotes.
2. Once you have located the relevant region, re-read it in full detail
   (default format with `--full`, scoped with `--tail N`) to see exactly
   which tools ran, with what inputs, and why. Without `--full`, long tool
   inputs and outputs are cut short.

The turn that dispatched you is the *most recent* turn in the lead's
transcript. What your task body describes is always in *earlier* turns --
never treat the dispatch turn itself as the subject.

Do NOT re-execute destructive operations you find in the transcript.
Reading it is enough.
