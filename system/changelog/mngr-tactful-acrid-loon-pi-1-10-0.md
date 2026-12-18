Workspaces run pi 1.10.0 (was 0.87.1). Each pi version is installed in a directory of its own, so an update no longer breaks the pi chats that are still running: a pi chat that had not answered since it last started used to fail every message with "Cannot find module" until it was restarted. Every install of a pi version gets the same dependencies, those published before a date set beside the version.

pi chats keep the behaviour they had on 0.87.1 unless the user set otherwise in `~/.pi/agent/settings.json`: the agent's terminal keeps the conversation in its scrollback, prompt caches are not kept warm with paid model requests for up to 30 minutes after each reply, and pi's MCP, codemode and tool-search built-ins stay off.

The chat app's test with a real pi agent runs in CI.
