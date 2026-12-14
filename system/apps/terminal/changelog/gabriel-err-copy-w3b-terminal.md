Terminal windows now say why a terminal ended or could not open, instead of "Connection Closed" or a JSON body, in the workspace's shared failure state.

- A terminal tmux cannot start says "This terminal couldn't start." with Try again, "Ask an agent to fix this" (a message, with tmux's text, to the chat about the terminal, opened beside the window), and tmux's own text behind "See details". One that tmux closed with an error says "This terminal closed." with Start a new terminal and the ask. One whose folder is gone says "This terminal couldn't open because its folder no longer exists." with Start a new terminal alone. Exiting the shell yourself still offers to reconnect.

- If Start a new terminal fails, a lasting toast says so, with the reason behind "See details" and "Ask an agent to fix this" (or, when nothing answered, that the workspace didn't answer, with no agent), and the window keeps showing the ending with its button.

- A terminal window whose page cannot load shows a page of its own: a name no terminal has, terminals not responding (with Try again only, since agents run in the same terminal server), saved terminals that cannot be read or were written by a newer version ("..., so terminals can't open.", with "Ask an agent to fix this"), or any other failure (with Try again and "Ask an agent to fix this"), the raw reason behind "See details".

- The agent appears only inside the workspace's desktop; a refused ask is the desktop's own toast. Report a bug appears only where no agent can be asked and Imbue Studio can open its bug report.

- The window's page and its failure page load the workspace's page kit stylesheet; the page's link to it was never filled in before.

- The test suite declares `app-manifest[testing]` (pytest and playwright for the shared shell stand-in helpers) in its dev dependencies.
