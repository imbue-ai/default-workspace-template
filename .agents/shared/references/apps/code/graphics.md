# Pages that are mostly visual effect

The browser keeps each layer of a page as bitmaps, and gives an app's window a
fixed amount of memory for them: about 25 times the pixels of a window that
fills the screen. A page that asks for more is not drawn in full: parts of it
blink, go blank or show stale content. A page of forms, tables, lists, charts
or text uses a few percent of it, however long the page is. Only a page built
for visual effect gets near it.

## What takes the memory

A layer costs its visible area at the scale it is drawn at. An element is a
layer of its own when it has a 3D transform, an animation or transition of
`transform` or `opacity`, or `will-change`, or when it sits above such an
element. What makes the cost large:

- **A surface in 3D.** Under `perspective`, a plane that recedes into the
  distance is kept at full resolution along its whole length, however small
  its far end is drawn. An element brought toward the viewer is kept larger
  than its own size, its shadow included.
- **A large element repainted on every frame.** An endless animation of
  something that has to be painted again (`background-position`, a gradient,
  `box-shadow`, an SVG attribute) holds the element's layer two to three times
  over.
- **Several layers each the size of the window**: parallax planes, large
  blurred shapes.

What costs next to nothing: `filter` and `backdrop-filter`, blur included; the
length of a page; many small layers; and a `<canvas>`, whose memory is its own
pixel size and is not counted against this.

## Lowering it

- Draw a large 3D surface at a quarter of its size and scale it up (a quarter
  of the `width` and `height`, and `scale(4)` at the end of its `transform`).
  It is kept at a sixteenth of the pixels and looks the same from a distance.
- Shorten a long plane, or split it and keep only the pieces near the viewer.
- Draw the scene on one `<canvas>`, in 2D or WebGL.
- Animate `transform` and `opacity` where the effect allows, and keep an
  endless animation of anything else to a small element.

`will-change` lowers nothing: it makes one more layer. The size of a layer as
the browser's developer tools or its `LayerTree` protocol report it is not
this memory.

## Measuring it

```bash
uv run --no-sync system/scripts/workspace_scripts/verify_app.py <name> --graphics
```

The report says whether the page fits and, for one that is close or over,
names the layers that take the most. Run it before a change meant to lower
the cost and again after it.

It measures the page as it loads. For a state the page reaches only once it is
used, drive the page there inside `measuring_graphics`, which opens it in the
browser the report needs, and run the script with `uv run --no-sync python`:

```python
from workspace_scripts.graphics_report import measuring_graphics, render_graphics_report

with measuring_graphics("http://127.0.0.1:<port>/") as measurement:
    measurement.page.click("<selector>")
    print(render_graphics_report(measurement.report()))
```

The measure is of the largest window on the kind of screen that gets the least
memory, so a page that fits it fits on every screen. Its answer is advice: a
page that is over needs one of the changes above, and one that is close is the
user's call.
