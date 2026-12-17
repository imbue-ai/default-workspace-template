The end-to-end tests that click "Connect your data" and "Build an app" in the checklist wait for its window to stop resizing first: a click while it moved could be lost, and the test then timed out.
