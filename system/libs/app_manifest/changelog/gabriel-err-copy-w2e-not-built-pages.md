`app_manifest.failure_pages` holds every app's "not built" page.

- `not_built_page_response(display_name, build, health_path)` is every app's page while its frontend is not built: the shared in-page failure state, centred in the window, saying "<name> isn't available right now. It comes back on its own once it is rebuilt.", with Reload, the build command behind "See details", and, inside a shell's window, "Ask an agent to rebuild it" (a refused ask is the shell's toast). It links the page kit, which `page_kit_stylesheet_response` serves from the shell's build at `PAGE_KIT_STYLESHEET_ROUTE`, and checks the health route, reloading once the build is there. `WORKSPACE_FRONTEND_BUILD` is the built-in apps' build command.

- `testing.assert_serves_the_not_built_page` checks an app serves that page under its own name, and the page kit beside it.
