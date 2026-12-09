/**
 * The switch that turns a chat over to its agent's terminal.
 *
 * The chat and the terminal are two renderings of one conversation, so this reads as a view
 * setting rather than a place to navigate to -- which is why it is a switch and not a button,
 * and why it sits in the composer's under-bar next to the model. In the phone layout the model
 * menu carries it as a row instead, and it shows here only while the terminal face is up.
 *
 * It draws the shared switch's look (`switchTrackClass`), since the whole toggle, label and all, is the switch.
 */
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { switchKnobClass, switchTrackClass } from "@imbue/workspace-ui/src/components/Switch";
import m from "mithril";

export interface TerminalViewToggleAttrs {
  on: boolean;
  onToggle: () => void;
}

export const TerminalViewToggle: m.Component<TerminalViewToggleAttrs> = {
  view(vnode) {
    const { on, onToggle } = vnode.attrs;
    return m(
      Button,
      {
        variant: "quiet",
        role: "switch",
        // Its 8px side padding matches the model selector's, so at rest the switch sits as far in from the
        // composer's right edge as the model's name does from its left. Switched on is a state, at full strength.
        extra: "terminal-view-toggle px-2 py-0.5 aria-checked:text-content",
        "aria-checked": on ? "true" : "false",
        "aria-label": "Source view",
        onclick: () => onToggle(),
      },
      [
        m("span", { class: "terminal-view-toggle-label" }, "Source view"),
        m("span", { class: switchTrackClass(on) }, m("span", { class: switchKnobClass(on) })),
      ],
    );
  },
};
