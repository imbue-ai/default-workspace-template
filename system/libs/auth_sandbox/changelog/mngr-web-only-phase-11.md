Adds the sign-in sandbox library: what runs inside the short-lived Modal sandbox that lets the web client sign a workspace in to a service through a streamed browser.

- A small HTTP service on port 8793 (`PUT /session`, `POST` and `GET /sign-in`, `POST /sign-in/cancel`, `GET /result`, `GET /browser-state`, `GET /health`), admitted by a control token whose digest the connector's claim installs, and readable from the web client's origin alone. Nothing in a sandbox runs a command a caller names.

- The sign-in program the service starts and can end, which signs in with `imbue-mngr-latchkey` as the desktop does, the claim watcher, the boot script and supervisord configuration, and the Modal image build (`python -m auth_sandbox.modal_image_build`), which has Modal keep the image for a year unless `--snapshot-ttl-seconds` names another lifetime.

- The library is its own uv project with its own lock, outside the root workspace, and is tested from its own venv.
