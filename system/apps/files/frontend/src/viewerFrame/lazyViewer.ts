/**
 * A viewer whose code loads only when a page that shows it opens: a viewer brings libraries many times the size of the
 * rest of Files, so no other page of Files loads any of it.
 */

import m from "mithril";

/** The viewer `load` gives, shown once its code has loaded; `name` names it in a failure ("the PDF viewer"). */
export function lazyViewer<Attrs>(
  load: () => Promise<m.ComponentTypes<Attrs>>,
  name: string,
): m.ClosureComponent<Attrs> {
  return () => {
    let viewer: m.ComponentTypes<Attrs> | null = null;
    let error: string | null = null;
    return {
      oninit() {
        load().then(
          (loaded) => {
            viewer = loaded;
            m.redraw();
          },
          (reason: unknown) => {
            error = reason instanceof Error ? reason.message : String(reason);
            m.redraw();
          },
        );
      },
      view({ attrs }) {
        // Mithril types a component's attributes as its own plus the lifecycle hooks every vnode may carry, which a
        // generic `Attrs` cannot show it has; these are the very attributes this component was given.
        if (viewer !== null) return m(viewer, attrs as Attrs & m.CommonAttributes<Attrs, unknown>);
        return m(
          "div",
          { class: "flex h-full items-center justify-center bg-surface-page p-6 text-center" },
          error === null
            ? m("div.spinner")
            : m("div", { class: "type-body text-danger-surface" }, `Couldn't load ${name}: ${error}`),
        );
      },
    };
  };
}
