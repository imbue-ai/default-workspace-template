- `machine` is a reserved app name: no app's manifest may carry it. It names the machine origin, the registry row the workspace's boot writes for the signed listener of the doorway that serves the workspace.

- `read_registry` leaves the `machine` row out without logging it, since it is an origin of the share and no app. The shell, the routines and every other reader of the registry see the apps alone.

- New optional manifest key and registry field `chat_message_path`: the path under an app's origin that takes (`POST`) a message for one of the workspace's chats, declared by the one app that holds them. It is a launch path but for one segment, the placeholder `{chat_id}` (`ChatMessagePath`, whose `for_chat` fills it with a chat's id, percent-encoded whole). The shell's workspace route for a message to a chat passes the owner's message there.
