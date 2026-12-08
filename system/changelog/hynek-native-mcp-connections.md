Add the `share-grants` dependency.

`.mngr/settings.toml` keeps `ENABLE_CLAUDEAI_MCP_SERVERS=false` in the host's env file as the workspace's one switch for the provider accounts' own cloud connections, and starts each codex agent with `-c features.apps=${ENABLE_CLAUDEAI_MCP_SERVERS:-false}` (`cli_args` under `[agent_types.codex]`) so codex follows the same line.

`uv.lock` records the chat app's new dependency on the `share-grants` library, which it reads the workspace's grants documents with to tell whether the workspace is shared.

The desktop interface's contracts describe the new manifest key `cloud_connections_path` (section 2) and the workspace routes `GET` and `PUT /api/workspace/cloud-connections` (section 5.7), and the workspace app model's contracts list the key on the chat app's row.
