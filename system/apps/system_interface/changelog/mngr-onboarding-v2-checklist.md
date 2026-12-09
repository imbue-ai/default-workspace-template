The first time a new workspace's agent goes to work, the desktop puts the onboarding checklist on screen instead of starting the show-around tour, once per workspace. The tour starts by itself only when the first conversation asked to see what Studio can do; otherwise it runs from the checklist's "Take a quick tour" or the launcher's "Show me around". Neither comes up by itself until a chat page has said where the first conversation stands (or ten seconds pass with none saying), so a desktop loaded again mid-conversation opens nothing over it.

- A checklist the desktop, the launcher or a shortcut opens goes at the bottom-left, 260 pixels wide, above the taskbar. One already open is raised where this browser placed it, or goes to the bottom-left in a browser that never placed it.

- The tour's last card and its exit badge stand up and to the right of the launcher field, clear of the checklist and the taskbar.

- As the tour ends, or is left early, it is recorded as finished before the checklist comes up, so the checklist shows its tour item done. The record's writes go out one at a time, in order.

- The page a stopped app shows while it starts ("Starting ...") scales its text to the window, so it shows whole in a small panel.

- The tour's card that snapped the chat to the right half is gone.

- A page can start the tour (`shell:start-tour`) and say how tall its content is (`shell:content-height`). When the app's `[window]` table declares `fits_content_height = true`, the shell fits the window's height to it, keeping its bottom edge, and again after the desktop is resized or the window is moved, resized or restored; the inventory's `window` carries the setting.

- `/api/tour` gains `is_checklist_offered`. A record without it reads as offered, so an existing workspace never has the checklist come up by itself.
