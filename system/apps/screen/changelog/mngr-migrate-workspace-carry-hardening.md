The integration test that checks the browser window fills the screen is marked flaky (MIND-1000): it failed once in CI because `wmctrl` could not read the window manager's client list.
