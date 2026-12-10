# The composer notice: telling a chat what failed in it, over its composer

## What it is for

Something done in a chat can fail: a send, a stop, a switch, a model pick, a queued message's Send now. The person
may already be looking at another chat by the time the answer comes, so the failure is told **in the chat it
belongs to**, in a notice over that chat's composer, rather than in a dialog over the page or a page-wide toast.
The message a failed send carried is back in the box under the notice, so nothing is lost while it is up.

The same notice, in a neutral tone, tells a message the composer held back on purpose: a slash command chat does
not take (it still works in the agent's terminal), `/login` or `/logout` typed into the composer (sign-in is
managed from the provider list), a `/compact` the chat app declined.

What is not a failure in a chat goes elsewhere: a failed action from the chat list, or a failure page's button
failing again, is a toast that names the chat (`frontend/src/chatToasts.ts`); a part of the page that could not be
drawn shows the shared in-page failure state in its place.

## Shape

`frontend/src/views/ComposerNotice.ts` draws it from the design system's banner (`bannerClass(..., {block: true})`),
the danger tone for a failure and the neutral tone for something held back:

- **One sentence.** No title: what failed and what to do are one sentence, so nothing is said twice. A refused send
  shows the chat app's own sentence for its case (`user_facing_message`); one the chat app has no sentence for is
  worded by `frontend/src/views/composer-failures.ts`, with the server's text behind See details.
- **See details**, collapsed, holding the status and the server's or the agent tool's own words.
- **The case's ways forward**, as buttons, the one it leads with in the primary style.
- **The remedies** of a failure that owes help (`FailureRemedies` from `workspace_ui`): "Ask an agent to fix
  this", or "Report a bug" in its place where the ask would go through what failed (the chat app cannot read its
  agent list). A refused ask is the shell's to tell, in a toast.
- **A dismiss control** on the right of the sentence.

At a narrow width the sentence wraps and the buttons wrap onto as many rows as they need; nothing is clipped.

## One per chat

The composer keeps one notice per chat (`MessageInput.ts`, keyed by chat id):

- It stays with its chat while the composer shows another, and is there again when the person comes back.
- A newer failure in the chat replaces it.
- A send that lands in the chat closes it, as does its dismiss control. While one of its own buttons is running
  (Try again, Restart), it cannot be dismissed and its buttons wait, since that run reports its own outcome here.
- A view that is not the composer (the model menu's Stop agent, the queued-message tap, the permission card's ask,
  the transcript's Compact) raises a failure into the same notice with `raiseFailureNotice(chatId, ...)`, and the
  chat root hands one in through the page's embed API (`tellFailure`) for a message from outside a chat that the
  chat would not take.

## Ways forward

What a notice offers follows the operation and the kind of failure, never a fixed set:

- **Try again** repeats the operation. For a send it is the send button again, under the failed send's id, so the
  chat app answers it as it answered the first send when that one was delivered after all. It is withheld where it
  cannot help: an agent that was down and would not start (Restart is the stronger way to bring it up), a chat that
  is gone, a signed-out account, a chat that never became an agent.
- **Send again**, for a send nothing answered or one mngr could not confirm: the message may have arrived, so the
  sentence says to check first, and the repeat is answered once for the same message.
- **Restart** restarts the agent, then sends. It ends whatever the agent was doing, which its tooltip says; it first
  brings anything queued in the harness back to the composer. Offered for a blocked input and an unreachable agent.
- **Turn on Source view**, where the agent itself refused and its terminal shows why.
- **Start a new chat** for a chat that is gone, **Choose a provider** for a signed-out account, and the case's own
  buttons for a switch, a queued tap or a slash command.

A failed Stop or switch repeats only itself; a failure with nothing to repeat offers only its remedies, if any.

## Where it is tested

`MessageInput.test.ts` holds each kind's sentence and buttons, the notice staying with its chat across a chat
switch and closing on a send that lands, and a newer failure replacing an older one. The chat's browser tests
(`imbue/chat/test_e2e.py`) drive the notice on the real page.
