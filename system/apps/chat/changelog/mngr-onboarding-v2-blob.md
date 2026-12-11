A new workspace's first chat now brings its welcome in on the agent's character, once, drawn in the workspace's colour as on the desktop. The character appears large in the middle of the chat, jumps, and lands beside "Hi, I'm your Studio agent.", which fades in; it glides down beside each of the next two messages as they fade in, then slides back up beside the first, where the chat's own picture of the agent takes over. The start suggestions rise once it has gone, about eight seconds in, and the composer can be typed in throughout.

- It starts once the provider page is off the chat, which in Imbue Studio is when that page's exit has finished, and only while the chat can be seen: a chat the workspace is not showing, or one opened at its own address in a background tab, waits until it is.

- It plays only in that first chat, before anything has been sent there. Reloading during it, or coming back later, shows the welcome as it ends without playing it again, and so does a second page of the same browser that was still waiting to play it.

- With reduced motion it does not play: the three messages and the suggestions are there at once. Sending a message while it plays, or turning on reduced motion, ends it at once.

- Nothing of the welcome shows ahead of the character, whichever of the chat's transcript and the chat list reaches the page first: the chat's document now says whether it is the welcome chat, the one a new workspace opened on (a `system-interface-chat-welcome` meta tag), as it says the chat's kind. A viewer the provider page does not cover, such as the chat opened at its own address, sees the welcome whole while it waits on that page; it is hidden when it starts to play.

- Suggestions rising in over the end of any chat no longer make the transcript bob. The pills start their rise 6px low, which lengthened the transcript's scroll for the 200ms of the rise, so a chat kept at its end went up by that much and back down; their layer now clips the rise.
