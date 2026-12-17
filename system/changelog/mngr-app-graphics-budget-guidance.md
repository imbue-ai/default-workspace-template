`verify_app.py --graphics` reports how much of the memory the browser gives a window for drawing a page takes as it loads: whether the page fits, is close, or is over, and which of its layers take the most. A page that is over is the one whose window blinks, goes blank in places or shows stale content. The report is advice: whatever it says, the call passes, and only a page that could not be measured fails it.

`workspace_scripts.graphics_report.measuring_graphics` is the same measurement for a script that first drives the page to a state it reaches only once it is used.
