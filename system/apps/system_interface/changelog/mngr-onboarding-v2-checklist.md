The first time a new workspace's agent goes to work, the desktop puts the onboarding checklist on screen instead of starting the show-around tour, once per workspace. The tour starts by itself only when the first conversation asked to see what Studio can do; otherwise it runs from the checklist's "Take a quick tour" or the launcher's "Show me around". Neither comes up while a chat page says the first conversation is still under way, nor, for up to 10 seconds after the desktop loads, before any chat page has said where it stands, so a desktop loaded again mid-conversation opens nothing over it.

- The tour's end no longer puts the checklist down the left of the desktop: its window shows where the checklist's manifest says its windows first open (the bottom-left corner, 260 pixels wide, above the taskbar), and one already open is raised where this browser placed it.

- The tour's last card and exit badge stand up and to the right of the launcher field, clear of the checklist and the taskbar. The card that snapped the chat to the right half is gone.

- A tour that ends, or is left early, is recorded as finished before the checklist comes up, so the checklist shows its tour item done.

- A page can start the tour (`shell:start-tour`).

- `/api/tour` gains `is_checklist_offered`. A record without it reads as offered, so an existing workspace never has the checklist come up by itself.

- `/api/tour` names the card a paused tour resumes at by its id (`resume_card_id`, in place of `resume_index`), so a card added or removed no longer moves it. A record that holds a position reads as the card that position held, so a tour paused before this release resumes where it stopped.
