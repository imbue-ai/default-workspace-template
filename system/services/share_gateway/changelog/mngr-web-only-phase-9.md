The gateway serves the machine origin: the registry's `machine` row, which is the address of the signed listener of the doorway that serves the workspace, and which the owner's hosted web client sends its signed requests to.

- Only the owner's session reaches it. `/_auth/verify` refuses a visitor with 403 whatever their grant, a grant of the whole workspace included, and a visiting agent's bearer token with 403 whatever its scope. A permission check that reaches the auth step for this origin is held to the session too.

- The owner's `GET /_health` names it like every registered origin: `services.machine` is its label.

- For a request that names the web client's origin, caddy answers the browser's permission check for every path of the origin (methods `GET, POST`; headers `Content-Type, Content-Digest, Signature, Signature-Input, X-Exec-Audience, X-Exec-Public-Key`), and every answer carries `Access-Control-Expose-Headers: Content-Digest, Signature, Signature-Input` beside the origin and the credentials allowance.

- The workspace routes' permission block and the web client's mark do not apply to it, although its row is internal.

- Caddy proxies it under the path a request arrived with and changes none of the headers a signature covers. A test holds that none of the doorway's content types (`application/vnd.imbue.doorway-key`, `-envelope`, `-refusal`) is one caddy compresses.

The README says who writes the share materials: a desktop, and the connector for a machine no desktop has adopted.
