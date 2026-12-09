- Workspaces, and the sign-in sandbox image, now install latchkey 3.32.0 (previously 3.30.1).

- The sign-in sandbox can sign in to GitHub by authorizing the Imbue Studio GitHub app: `POST /sign-in` takes `is_github_app`, and `GET /health` names `GITHUB_APP_SIGN_IN` among the sandbox's capabilities so that a web client asks for it only of a sandbox that can. This needs the template pinned to an mngr that has `Latchkey.auth_browser_github_app`.
