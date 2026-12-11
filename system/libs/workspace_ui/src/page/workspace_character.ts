/**
 * The imbue character for a page built as plain HTML: one classic script, which the shell builds and an app serves
 * at `/_static/workspace_character.js`, defining `<imbue-character mood="idle|working" size="96">`. It is the shell's
 * own `ImbueCharacter` (the same rig and moods), so a page that loads it draws the character the shell draws, in the
 * same colour. Apart from the page kit because the kit runs before every plain page's first paint, and
 * only a page that draws the character should pay for its rig.
 */

import m from "mithril";
import { ImbueCharacter } from "../character/ImbueCharacter";
import type { CharacterMood } from "../character/poses";

export const IMBUE_CHARACTER_TAG = "imbue-character";

/** A theme's avatar colour, else what the shell's default theme sets it to: the workspace colour, which the page kit
 *  wears. Only the shell's own stylesheet sets the default, so a plain page would otherwise draw the fixed red. */
const PAGE_CHARACTER_COLOR = "var(--desk-avatar-color, var(--color-surface-primary-bold))";

function moodOf(element: Element): CharacterMood {
  return element.getAttribute("mood") === "working" ? "working" : "idle";
}

function sizeOf(element: Element): number | undefined {
  const size = Number(element.getAttribute("size"));
  return Number.isFinite(size) && size > 0 ? size : undefined;
}

class ImbueCharacterElement extends HTMLElement {
  static readonly observedAttributes = ["mood", "size"];

  connectedCallback(): void {
    this.draw();
  }

  attributeChangedCallback(): void {
    if (this.isConnected) this.draw();
  }

  disconnectedCallback(): void {
    // Removes the component, which stops its frame loop.
    m.render(this, null);
  }

  private draw(): void {
    m.render(this, m(ImbueCharacter, { mood: moodOf(this), size: sizeOf(this), color: PAGE_CHARACTER_COLOR }));
  }
}

if (customElements.get(IMBUE_CHARACTER_TAG) === undefined) {
  customElements.define(IMBUE_CHARACTER_TAG, ImbueCharacterElement);
}
