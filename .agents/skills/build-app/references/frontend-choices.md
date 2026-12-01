# Frontend choices

Use these default choices unless the user has requested something different, or the specific task clearly requires a different choice.

## Overall design
Clean, modern, functional design. No unnecessary gimmicks.

## Start from the workspace's design system
A new app looks like the rest of the workspace unless the user asks for a look of its own: the design system
(`docs/system/design-system.md`) is the default, not a suggestion. Concretely:

* Colours, type, sizes, radii, shadows and motion come from its tokens: `var(--surface-page)`, `var(--content)`,
  `var(--primary-surface)`, `var(--radius-lg)`, ... and the `type-*` roles. No hex colours, no font stacks of your
  own, no pixel font sizes.
* Controls are the system's: on the page kit, plain `<button data-variant="primary">`, text inputs, selects and
  checkboxes are drawn as its components, and `data-part="tile"`, `"list-row"`, `"badge"`, `"menu"` and the
  `.banner` / `.toast` classes cover the rest; on the shared library, its components (`Button`, `inputClass`,
  `createMenu`, `badgeClass`, `cardClass`, ...).
* The Style Guide app shows every token and component live; match what it shows.
* The type is the workspace's (`var(--font-sans)`, `var(--font-mono)`), which the page kit loads.

When the user asks for a look of their own (a brand colour, a playful font, a dark dashboard), build exactly that:
their taste wins over the system, for that app or that piece of it. Keep using tokens for everything they did not
ask to change, so the rest still follows the workspace and its themes.

## Cards
Don't over-use visible cards in your design.

## Dark mode
The workspace has no dark mode. Build one only when the user asks for it.

## On writing
Words appear in a design for one reason: to make it easier to understand and use. They are design content, not decoration. Bring the same intentionality and minimalism to copywriting that you would bring to spacing and color. Before writing anything, ask what the design needs to say, and how it can best be said to help the person navigate the experience.

Write from the end user's perspective. Name things by what users will understand in simple language, not by how the system is built. A user manages notifications, not webhook config. Describe what something is or does in plain terms rather than selling it. Being specific and legible to new users is always better than being clever.

Use active voice as default. A CTA says exactly what happens when it is used: "Save changes," not "Submit." An action keeps the same name through the whole flow, so the button that says "Publish" produces a toast that says "Published." The vocabulary of an interface is the signposting for someone navigating the product. Cohesion and consistency are how people learn their way around.

Treat failure and emptiness as moments for direction, not mood. Explain what went wrong and how to fix it, in the interface's voice rather than a person's. Errors don't apologize, and they are never vague about what happened. An empty screen is an invitation to act.

Keep the tone conversational: plain verbs, sentence case, no filler, with tone matched to the brand and the audience. Let each written element do exactly one job.