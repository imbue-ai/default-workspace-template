# What stops a message, and what the user sees: the whole picture

Four things now decide what happens when a message does not reach an agent. Three exist; one is proposed.
They were built at different times for different reasons, and the point of this document is to say plainly where each one applies, so the next change lands in the right layer instead of a fourth one.

Read this before touching the send path.

## The layers, in the order a message meets them

### 1. Composer guards -- the harness says "not from here"

**Where:** `MessageInput.ts`, driven by `HarnessSpec.popups` shipped over `/api/harnesses`.
**When:** before anything is sent, on the text the user typed.

A harness declares which slash commands the chat refuses, and why. A `composer_command` popup matches the first token of the message; a match opens a notice and the message is never sent. `PopupAction.OPEN_AUTH` routes `/login` to the auth surface; `PopupAction.NOTICE` explains the refusal.

**Recently gained a custom body.** `HarnessPopup.notice_body` lets a harness say *why* a specific command is declined, replacing the default "You can still send it from the agent's terminal". The composer stays free of per-command branching -- which is the whole reason these are declared server-side.

This layer is per-harness and pre-send. It cannot know anything about the agent's current state, because nothing has been looked at yet.

**Gap worth naming:** claude declines `/config`, `/diff`, `/cost` and friends, but *not* `/model`, `/fast`, `/effort` -- those are the model bar's own typed commands and must get through. Typed by hand from chat they reach the TUI, open a picker, and the display rules hide the message from the transcript, so the user sees a picker appear for no visible reason.

### 2. Send preflight -- mngr says "something already owns the input"

**Where:** `mngr_claude/dialogs.py` and `_preflight_send_message`, inside mngr.
**When:** at send time, before pasting, by reading the agent's pane.

This is the dialog registry. `classify` reads a `capture-pane` snapshot and returns what is holding the input, then `deal_with_dialogs` acts on it, looping because dismissing one surface can reveal another.

Three kinds, told apart by what answering one costs:

| kind                   | example                                                                | what mngr does                                                                    |
| ---------------------- | ---------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| benign, recognised     | the theme / model / effort pickers, the settings window                | Escape it; the conversation is untouched                                          |
| non-benign, recognised | model-switch and effort-switch confirmations, usage limit, LSP install | answer it, but only on the option named for it, and only if the operator opted in |
| unrecognised           | anything else holding the input                                        | refuse the send, with an actionable error                                         |

Shell mode rides the same loop: an empty `!` strand self-clears with Backspace, a human's unsubmitted `!<command>` refuses.

**The operator's consent is a named token**, not a wildcard. `ALL_KNOWN_DIALOGS` covers everything mngr can name, each on the option named for it, so the set grows with the catalogue without ever becoming a guess. A surface nobody has looked at is refused whatever the list says -- answering one would mean guessing, which would be a separate feature behind a flag of its own.

**What makes any of this work is positional.** The input box is identified by being at the *bottom* of the pane, not by the `❯` glyph, because Claude renders every past user turn with that same glyph at column 0. A whole-pane search reports "the box is here" for any conversation with history, however the pane is really occupied -- which is why dialog detection silently did nothing before this was fixed.

This layer knows the pane and nothing about the UI. It reports in words meant for a human.

### 3. The failure notice -- the chat says what went wrong

**Where:** `MessageInput.ts`, fed by the send endpoint.
**When:** after a send has failed, whatever the reason.

The reason now travels: `send_to_agent` returns the harness's own words rather than a bool, and the chat path raises them as `SendFailedError` so the endpoint answers with that text instead of "0 successful agents". The chat shows it in a notice over the chat's composer rather than a native alert or a dialog.

**Deliberately not a harness popup**, though it looks like one. The `composer_command` and `turn_check` triggers both fire in the frontend, before a send, off what the user typed. A send failure is the backend reporting, after the fact, that something refused -- and every harness can fail a send, so declaring it per harness would be wrong.

### 4. Recovery actions -- built

The message is back in the composer whichever way the send failed; Try again repeats the operation, Restart restarts the agent and sends, and the notice's dismiss control closes it. Specified in `send-failure-notice.md`.

**One notice per chat, one way in.** The composer keeps one notice per chat (`ComposerNotice.ts`), over its composer, not a dialog: it stays with its chat while another is shown, a newer failure replaces it, and a send that lands closes it. A view that is not the composer raises a failure through `raiseFailureNotice`, so the queued-message flush reports into the same notice rather than a system alert. Nothing in the send path calls `alert` any more.

The load-bearing decision: **actions attach to the operation, not the failure.** Any send can fail, and in every case the same three ways out apply, so there is no per-failure branching -- only the explanation varies, and that already arrives from layer 2. A failed *interrupt*, which shares this notice, repeats only itself.

## How they fit

Each layer answers a different question, and none can answer another's:

- **1** knows what the user typed. It cannot know the agent's state.
- **2** knows the pane. It cannot know what the UI should show.
- **3** knows how to tell the user. It cannot know why -- it repeats what 2 said.
- **4** knows what to do about it. It needs 3's text and 2's honesty about what failed.

The chain only works because layer 2 stopped flattening its reason into a bool. Before that, layer 3 could only ever say "0 successful agents", and layer 4 would have been a prettier box around nothing.

**Where a new change belongs:**

- "this command should not be sent from chat" -> layer 1, as a declared popup, with a `notice_body`.
- "mngr should handle this surface" -> layer 2, as a catalogue entry, benign or with a named option.
- "the user should be told differently" -> layer 3.
- "the user should be able to do something about it" -> layer 4.

## Layer 0 -- the terminal underneath, and who decides what the user sees

Below all four sits the tmux pipeline the send-keys harnesses drive (claude, antigravity and grok; codex and pi subclass `BaseAgent` directly and use none of it). Two failures live there, specified in mngr's `specs/tmux-pane-lockdown/spec.md`: a pane in a mode swallows `send-keys` while `paste-buffer` still delivers, and `session:window` resolves to the window's *active* pane, so one split delivers into another shell silently. Both are fixed by targeting the agent's pane ID, stored in a tmux session user-option, and clearing modes before every send.

**That layer also settles who names the buttons.** A pane that no longer exists cannot be recovered from the chat -- Try again is guaranteed to fail, and only a restart helps. But mngr must not be the one saying "offer Restart": it is the terminal interface, and Restart, Try again and "returned to the composer" are workspace concepts that mean nothing to `mngr message`. So mngr names the KIND of failure and the workspace maps kinds to buttons:

| kind                     | means                                                                                                    | workspace offers                                                                                                                                                        |
| ------------------------ | -------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `agent_unreachable`      | the agent was down and the send could not start it; nothing was typed                                    | the chat app tries once more itself; only when that fails too: Restart -- Try again withheld, since Restart is the stronger way to bring it up                          |
| `input_blocked`          | a dialog or shell mode holds the input                                                                   | Try again, Restart                                                                                                                                                      |
| `not_ready`              | the harness is still coming up; nothing was typed                                                        | the chat app tries again itself, after 1, 2 and 4 seconds; only when the last try fails too: Try again                                                                  |
| `state_unknown`          | mngr could not read the agent's state, usually on a host too loaded to answer in time; nothing was typed | the chat app tries again the same way; only when the last try fails too: Try again, Restart, with the chat's own sentence                                               |
| `submission_unconfirmed` | the text was typed and Enter sent, but nothing confirmed the agent took it                               | the chat app sends it once more itself; only when that send is unconfirmed too: Send again -- Restart withheld, and the notice says to check the agent's terminal first |
| `agent_not_found`        | the agent was not where the chat looked; nothing was typed                                               | Try again, Restart, with the chat's own sentence                                                                                                                        |
| `not_submitted`          | the agent never took the message, and mngr cleared it from its input box; nothing was delivered          | Try again, Restart, with the chat's own sentence                                                                                                                        |
| `unknown`                | unclassified; the text may have been typed                                                               | the chat app sends it once more itself, as for `submission_unconfirmed`; only when that send fails too: Try again, Restart                                              |

**Built.** `MessageResult.failures` carries one `AgentSendFailure` per agent (name, reason, kind), with `failed_agents` kept as a derived view so `mngr message`'s exit code and output are unchanged. The reason carries no "failed to send to X" framing: every consumer has the name already and adds its own. The kind travels through `SendFailure`, the send endpoint returns it beside the detail, and the chat maps it: `agent_unreachable`, which reaches the notice only after the chat app's own second try failed too, withholds Try again and offers Restart, the stronger way to bring the agent up. Anything unclassified reads as `unknown`.

`submission_unconfirmed` is the one kind where the chat cannot tell whether the message arrived: the agent may already hold it in its input, or be running a turn on it, or may never have taken it. Not sending a message that never arrived is worse than sending one twice, so the chat app sends it once more, to the same place, on its own (`MngrMessenger.send_to_agent`). When that second send lands, the send succeeds and the message route answers it `{"status": "resent"}` rather than `"ok"`. The page then shows the message as usual, with one small line under its bubble, "Sent again", and a "?" that opens one fixed sentence: "Imbue Studio couldn't confirm the agent received this message, so it sent it again. If the first copy arrived too, the agent may see it twice." If the first copy did arrive, the transcript holds the message twice; the second copy folds into that line rather than showing as a second bubble. The chat app keeps these sends, each with when it began (`resent_sends` on the chat's snapshot, the last 20 per chat), so every window shows the same, after a reload too; a restart of the chat app forgets them, and both copies then show as any other messages. This covers every path a second send can take: a message held through a chat switch, and an Antigravity block that lands on a later flush pass after an earlier one was not seen to. A copy that lands after the chat's next send is not folded, since the user may have sent the same words again themselves.

`unknown` gets the same treatment. mngr could not classify the failure, so it may have come after the text was typed, and the chat knows no more about whether the message arrived than it does for `submission_unconfirmed`. It is sent once more to the same place, and answered `"resent"` when that lands.

When the chat app's own second send fails, that failure is the answer, and the message is never sent a third time on its own. A second `submission_unconfirmed` gets the notice (as does a repeat of a send the chat app is still delivering, which it answers 503 `submission_unconfirmed`): it is titled "Couldn't confirm your message arrived", says the agent may already have the message and to check its terminal before sending it again, and offers Send again, which is Try again under a name that says what it does. Restart is withheld because restarting would cut off a turn the agent may be running on this message and then send it again. mngr's reason for this kind is its diagnostics, the whole pane included, so the notice shows its own sentence instead of the detail. The message goes back in the composer like any failed send's, in case the agent never takes it. If the agent's turn for it does reach the transcript (a new user turn holding exactly the text that was sent), the copy comes back out of the composer and the notice closes, even after it was dismissed. This is what stops the user from sending it once more from there. A turn that lands while the failure is still on its way back counts too, so that notice never opens.

The notice speaks for itself on every classified kind. mngr's reasons are written for its command line, so the chat app answers each kind with its own sentence as `user_facing_message` (`_SEND_FAILURE_SENTENCES`, `server.py`), and keeps mngr's reason as the detail, behind See details. An agent the send had to start, whose start failed, is the chat app's own kind, `agent_start_failed`, apart from mngr's `agent_unreachable`: its sentence says to try again and it owes the person help, so the notice offers Try again and "Ask an agent to fix this" rather than Restart. Only the chat app knows which case it met, so the notice shows its sentence as written and adds a line only when it offers Restart. `unknown` and `submission_unconfirmed` carry no sentence: the notice words those itself. A kind the page does not know offers Try again alone. A send to a chat that never became an agent (its create failed, or it was closed before it launched) offers neither Try again nor Restart, since no agent is behind it; its notice says the message wasn't delivered and keeps the reason behind See details. A message the chat app was already holding for a chat being created is dropped with the chat when it is deleted from anywhere. The discard carries the dropped messages, in the order held, and a page that connects within 15 minutes of it is told it too, so the page that sent them puts back exactly those, with the same notice, whether the discard reached it before its send's own answer or while its socket was down. The page keeps what only it knows: which held messages were typed there, and their attachment chips. The label is Restart, which says what the button does.

`submission_unconfirmed` applies to the harnesses whose sends mngr types into a TUI: Claude, where mngr reads the screen first, so it is rare, Antigravity, and Grok. pi and opencode are not typed into: pi's sends go into an inbox file its extension reads, and opencode's are POSTed to its server. Neither reports this kind, and their failures read as `unknown`, which takes the same single resend. A pi send that was only slow to start a turn stays in the inbox, so that resend can deliver it twice. Codex's sends go through its app-server, which answers each one, so they never come back unconfirmed. Antigravity's are typed by its watcher's flush, which sends a block it did not see land again itself, on a later pass and only while no turn is open, so the chat app does not repeat that send at once. Grok's go through the chat app's own send both when a send finds grok free and when its outbox types the held block, so both take that single resend; a held block mngr still did not deliver stays held, and is typed again only with a newer message or a shoulder tap.

`agent_not_found` and `not_submitted` reach the notice only when the chat app's own resend missed too: it looks the agent up again after `agent_not_found`, and sends once more to the same place after `not_submitted`. Nothing was delivered either way, so a plain Retry is the right offer.

`not_ready` and `state_unknown` mean mngr refused before typing anything, so the chat app tries again after 1, 2 and 4 seconds, and only a failure on the last try reaches the notice. `state_unknown` is read before anything else in a send, so those tries take seconds. Each `not_ready` try goes through mngr's own 30-second wait for the input box, so they can take about two minutes. `agent_unreachable` means the send found the agent down and could not start it; a start can fail for a passing reason, so the chat app tries once more at once. None of these tries can double a message.

A stop of the agent ends every one of the chat app's own repeats, these and the resends above, including the send at a freshly discovered location. Stop's drain hands an in-flight message back to the composer, so another try could land a message the user took back, in the turn they stopped, with its copy still in the composer. A send whose text the stop's block carries answers `withdrawn` rather than failing, so the page neither opens a notice nor restores a second copy. A stop that fails hands nothing back, and the send fails as usual.

## What Try again and Restart actually are

Neither is a new behaviour invented for the notice, and they must not become one:

- **Try again is the send button** -- the same call the composer makes, re-running preflight, able to fail again with a different reason. It goes under the failed send's send-time id, so when that send was taken after all (its answer was lost on the way back), the chat app answers the Try again as it answered the first send (`send_ledger.py`) instead of delivering the message twice. A send that failed for want of an answer (the chat app could not be reached, so nothing can send the message again) may have been delivered too. Its notice says the workspace didn't answer and the message may not have been delivered, and offers only Send again, which repeats the same id, so the chat app answers it as it answered the first send rather than delivering it twice. Restart is withheld (Restart's restart could lose a message the agent shows but has not written down, and its repeat under the same id would be answered without sending it again), and the same watch as for `submission_unconfirmed` takes its composer copy back out and closes its notice when its turn lands. It goes out once (`is_single_send`): the user pressed it knowing the agent may already have the message, so an unconfirmed Try again or Send again is not repeated on its own.
- **Restart is a guaranteed restart, then that same send.** Deliberately not what Stop does: Stop's `drainToComposer` dispatches to the harness's own interrupt-to-composer, which for claude can be a native chord that never restarts the process, and a wedged agent is exactly what Restart is for. It takes Stop's queue rescue first (best-effort, since the agent being forced is often the stuck one) and then restarts regardless -- the restart SIGKILLs the agent and would otherwise take the queue with it.

## The two known rough edges

**A stray Enter can answer a dialog nobody looked at.** `submit_message_and_confirm` re-sends Enter while it cannot confirm delivery, gated on the pane still showing the pasted message. That gate is a substring test: `/effort` normalizes to `effort`, and the picker it opens is headed **Effort**, so the gate reads the open picker as an unsent message and presses Enter at it -- confirming whatever row was highlighted. `/model` has the same shape. The gate's own comment states the assumption that fails: a stray Enter on an empty input row is a no-op, but on a selector it picks a row.

This is the exact thing layer 2 exists to prevent, happening one layer down, and it predates all of this.

**An attachment that fails to upload now refuses the send** and names the file, rather than being dropped from the message with its chip cleared a moment later.

**Bare `/effort` and `/model` are invisible.** Layer 1 lets them through by design, the display rules hide them, and layer 2 will Escape the picker at the next send -- so the user's action produces a picker that appears, does nothing, and vanishes.

## Where each piece lives

| piece                          | file                                                     |
| ------------------------------ | -------------------------------------------------------- |
| declared popups, `notice_body` | `imbue/system_interface/harnesses/registry.py`           |
| composer guard, notices        | `frontend/src/views/MessageInput.ts`                     |
| the notice over the composer   | `frontend/src/views/ComposerNotice.ts`                   |
| dialog catalogue, `classify`   | `mngr_claude/imbue/mngr_claude/dialogs.py`               |
| preflight, consent tokens      | `mngr_claude/imbue/mngr_claude/plugin.py`                |
| the reason's route to the UI   | `imbue/system_interface/agent_discovery.py`, `server.py` |
| Enter retry and its gate       | `mngr/imbue/mngr/agents/tui_utils.py`                    |
