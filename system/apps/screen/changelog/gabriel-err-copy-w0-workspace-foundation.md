The integration test for the browser launch path starts a fresh service life with no saved browsers, so a browser an earlier test in the module left behind (stopped, remembering its tabs) no longer lands its tab in this test's checkpoint when CI runs the tests in a different order.

The live integration tests are marked flaky (MIND-957): whichever runs first in a CI sandbox starts the stack, and neko can fail to bind its fixed media port 59000 when another process in the sandbox holds it.
