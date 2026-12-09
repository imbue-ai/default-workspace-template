- Workspaces, and the sign-in sandbox image, now install latchkey 3.32.0 (previously 3.30.1).

- The sign-in sandbox can sign in to a service by a method the service has beside its own sign-in: `POST /sign-in` takes `method`, and `GET /health` lists the methods the sandbox runs, by service (`sign_in_methods`), so that a web client names one only to a sandbox that can run it. GitHub has `APP`, which authorizes the Imbue Studio GitHub app in place of creating a token. This needs the template pinned to an mngr that has `Latchkey.auth_browser_by_method`.
