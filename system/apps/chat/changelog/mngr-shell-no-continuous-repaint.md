The first run's welcome character is drawn on canvases, as the desktop's imbue character now is, and holds still while it is hidden (before its first move, and once the shell has flown it to the desktop) instead of animating unseen. It looks and moves as before.

`test_e2e.py::test_the_checklists_build_an_app_entry_asks_the_main_chat_for_help_and_shows_only_the_request` is marked flaky, so CI retries it: on this branch it timed out once waiting for the "Build an app" request to reach the main chat (run 49877803477, at `251b10e696`) and passed in the runs before, and on `main`.
