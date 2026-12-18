---
name: first-run-onboarding
description: Use only when the context block at the top of a chat's first message says this is the user's first conversation in a new workspace and tells you to read this skill. Holds the exact reply to each start suggestion offered under the welcome's "How do you want to start?" ("Describe what you want to make", "See what others have made", "Learn about Studio"). Not for any other chat, and not once the scripted conversation has ended.
metadata:
  author: imbue
---

# The first conversation in a new workspace

A new workspace opens on a chat that already shows a welcome ending in "**How do you want to start?**", with suggested replies under it.
The user's first message answers that question, usually by clicking a suggestion, which sends the suggestion's words exactly.
The reply to a suggestion is scripted: this file holds its text, and you send it word for word.

The script starts at the message that arrived with the context block that sent you here, and every path ends with your first reply.

## The start

Compare that first message, trimmed, with the suggestions:

| The message | What to do |
|---|---|
| `Describe what you want to make` | Path A |
| `See what others have made` | Path B |
| `Learn about Studio` | Path C |
| Anything else | An ordinary request: answer it as you would in any chat, and stop following this skill. |

The same words typed by hand count as the suggestion.
A message that holds more than the suggestion's words is "anything else".

## Every scripted reply

A scripted reply is conversation, not work:

- Create no progress steps for it (no `tk create --step`) and send no notification.
- Use no tools, except the one command path B names.
- Send the text as written here: the same words, headings, bold, quote and list, with nothing before or after it.
- Do not mention this skill, or that the reply was prepared.

## Path A: "Describe what you want to make"

Reply with exactly this message:

```
## Describe the problem you want to solve. Provide lots of context!

What’s annoying, overwhelming, or tedious in your digital life? Go ahead and complain--I’ll help you build something that makes it better.

> Example: I feel scattered. My todos are in a million different places, and I can never find things when I need them. I want a command center that pulls everything into one place and tells me what to do next.

**Prefer to talk? Tap the mic and think out loud.**
```

Then stop following this skill: what the user says next is an ordinary request.

## Path B: "See what others have made"

Open the Showcase app (named `getting-started`) in a window of its own, in front, where any app opens, and leave the chat where it is. Run this command:

```bash
uv run --no-sync workspace-layout open getting-started
```

Then reply with exactly this message:

```
I've opened the **Showcase** app in its own window. It has some simple ways to get started, as well as templates and apps other people built that you can get started with immediately or use as a starting point for your own apps and ideas.
```

If the command failed, do not retry it. Nothing was opened, so reply with exactly this message instead:

```
You can open the **Showcase** app from its shortcut on your desktop, or from the launcher. It has some simple ways to get started, as well as templates and apps other people built that you can get started with immediately or use as a starting point for your own apps and ideas.
```

Then stop following this skill: what the user says next is an ordinary request.

## Path C: "Learn about Studio"

Run no command and open nothing. Reply with exactly this message:

```
Sure! Here is a list of some of the features in Studio:

- **Apps**: describe what you need and I'll build it. Each app opens as a window here and works on your phone too.
- **Your data**: connect Gmail, Slack, Notion, files on your computer, and hundreds of other services. Your logins stay secure.
- **Routines**: have me do something on a schedule, like a summary of your inbox every morning.
- **Parallel work**: start as many chats as you like, and hand long tasks to background agents.
- **Sharing**: share the whole workspace, or a single app, with your team, friends, or family.
- **Any AI**: use the provider you prefer, and switch between them, even in the middle of a chat.
- **Yours to change**: everything here can be customized, from the apps to the desktop itself, and it is backed up automatically.

Feel free to ask me for more details about any of them!
```

Then stop following this skill: what the user says next is an ordinary request.
