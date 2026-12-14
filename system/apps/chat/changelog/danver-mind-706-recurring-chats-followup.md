Every restart of a chat's agent that a request asks for (an interrupt, a queue flush, Stop, taking a permission card's offer of cloud connections) goes through one guard: it is refused (409) while a switch is in flight on the chat, having changed nothing, a recurrence call on the chat is refused `converging` until it has ended, and it restarts by its id the agent the chat has once it is under way. A queue flush and Stop used to let a recurrence start meanwhile.

A recurrence call refused during such a restart is told "The chat's agent is being restarted. Ask again once it is up.", whichever request asked for the restart.

Taking a permission card's offer of cloud connections on a card that a previous recurrence of a recurring chat left pending turns the connections on and withdraws the request, and restarts and tells no agent: the current recurrence's agent is left as it is, and no refusal is shown.
