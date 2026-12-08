Add the `share-grants` dependency.

`.mngr/settings.toml` keeps `ENABLE_CLAUDEAI_MCP_SERVERS=false` in the host's env file as the workspace's one switch for the provider accounts' own cloud connections, and starts each codex agent with `-c features.apps=${ENABLE_CLAUDEAI_MCP_SERVERS:-false}` (`cli_args` under `[agent_types.codex]`) so codex follows the same line.

`uv.lock` records the chat app's new dependency on the `share-grants` library, which it reads the workspace's grants documents with to tell whether the workspace is shared.

New optional manifest key and registry field `cloud_connections_path`: the path under an app's origin that reads (`GET`) and changes (`PUT`) whether the workspace's agents load their provider accounts' cloud connections, declared by the one app that holds that setting. `forward_port.py` copies it onto the app's registry row, and clears it off the row of a manifest that no longer has it. The chat app declares it.

New shell routes `GET` and `PUT /api/workspace/cloud-connections` (`cloud_connections.read`, `cloud_connections.write`), for the owner alone, read and change that setting by passing each request over loopback to the registered app that declares a `cloud_connections_path`, so a client outside the workspace, the web version of Imbue Studio included, can reach it. An app that does not answer is `503 CLOUD_CONNECTIONS_UNAVAILABLE`, one from before the setting could be reached this way is `501 CLOUD_CONNECTIONS_UNSUPPORTED`, and a change the app refuses, such as turning the connections on in a shared workspace, is `403 CLOUD_CONNECTIONS_REFUSED`. The desktop interface's contracts, sections 2 and 5.7, describe both.
