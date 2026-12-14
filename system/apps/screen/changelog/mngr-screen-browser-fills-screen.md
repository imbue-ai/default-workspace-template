The browser on the Screen fills it: after every launch of Chromium (a first start, a start after a stop or a crash, a stack's restore) and after every applied Screen size change, the service has the window manager maximize the browser's main windows. Chromium's `--start-maximized` alone left the window at the bounds its profile saved or at its default size, often wider than the Screen, with only its left part in view.

Pop-ups, DevTools windows, dialogs, other programs' windows and a Chromium the service did not launch are left alone, and a window restored or resized by hand stays so until the next launch or size change.

A Screen of fixed size (`SCREEN_FIXED_SIZE`, an auth sandbox's) is unchanged: the service sizes no window there. A window tool that fails is logged and changes nothing else.
