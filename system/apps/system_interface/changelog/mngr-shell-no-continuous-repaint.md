The idle desktop no longer repaints every frame for the imbue character or the tour's outline, so a page that runs the shell short of graphics memory no longer starves the taskbar into flickering on their account.

- The imbue character is drawn on canvases rather than as an SVG whose path was rewritten every frame. It looks and moves as before, in the theme's colours, with its shadow on the floor, sharp at every pixel density and in flight. The floating avatar held out of sight until a flight lands it holds still instead of animating unseen.

- The tour's outline (the ring around what a card points at, the card's bubble and its tail) turns by a transform that the compositor runs, rather than by animating its gradient's angle, which repainted every band each frame. It looks the same, and the tail still turns with its bubble.

- The frontend style guide states the rule ("Nothing repaints while the shell sits still": motion that never ends animates only `transform` or `opacity`, a drawing that changes every frame is a canvas, and something out of sight holds still), and a browser test holds the shell to it by counting the tiles the compositor rasterizes while the shell sits still, with the character idle and working and with the tour's card and ring up.
