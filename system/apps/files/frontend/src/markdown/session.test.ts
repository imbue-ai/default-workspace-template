import { describe, expect, it, vi } from "vitest";

import type { PageMessage } from "./protocol";
import { MarkdownSession, type MarkdownSessionOptions } from "./session";

const THEME = { "--c-text-primary": "#202020", "--c-accent": "#2f6b4f" };

function sessionOver(options: Partial<MarkdownSessionOptions> = {}) {
  const sent: PageMessage[] = [];
  const followLink = vi.fn();
  const onChange = vi.fn();
  const session = new MarkdownSession({
    path: "/home/user/workspace/notes/plan.md",
    text: "# Plan\n",
    origin: "http://files.localhost:8300",
    fragment: "",
    send: (message) => sent.push(message),
    loadCode: async () => "viewer code",
    theme: () => THEME,
    followLink,
    onChange,
    ...options,
  });
  return { session, sent, followLink, onChange };
}

describe("a markdown file's session with its frame", () => {
  it("hands the frame's bootstrap the viewer's code", async () => {
    const { session, sent } = sessionOver();
    await session.receive({ type: "booted" });
    expect(sent).toEqual([{ type: "code", code: "viewer code" }]);
  });

  it("sends the viewer the page's look, then the file's text and the fragment the page's address ends in", async () => {
    const { session, sent } = sessionOver({ fragment: "setup" });
    await session.receive({ type: "ready" });
    expect(sent).toEqual([
      { type: "theme", values: THEME },
      { type: "render", text: "# Plan\n", fragment: "setup" },
    ]);
  });

  it("is loading until the viewer says the document is drawn", async () => {
    const { session, onChange } = sessionOver();
    expect(session.state).toEqual({ status: "loading" });
    await session.receive({ type: "shown" });
    expect(session.state).toEqual({ status: "shown" });
    expect(onChange).toHaveBeenCalled();
  });

  it("sends a change of the page's look once the viewer is listening, and not before", async () => {
    const { session, sent } = sessionOver();
    session.themeChanged({ "--c-text-primary": "#eeeeee" });
    expect(sent).toEqual([]);
    await session.receive({ type: "ready" });
    session.themeChanged({ "--c-text-primary": "#eeeeee" });
    expect(sent[sent.length - 1]).toEqual({ type: "theme", values: { "--c-text-primary": "#eeeeee" } });
  });

  it("says why it cannot show the file: the viewer would not load, could not draw it, or its frame left", async () => {
    const unloadable = sessionOver({ loadCode: async () => Promise.reject(new Error("Couldn't load it: gone")) });
    await unloadable.session.receive({ type: "booted" });
    expect(unloadable.session.state).toEqual({ status: "failed", message: "Couldn't load it: gone" });

    const undrawable = sessionOver();
    await undrawable.session.receive({ type: "failed" });
    expect(undrawable.session.state).toMatchObject({ status: "failed" });

    const left = sessionOver();
    left.session.frameLeft();
    expect(left.session.state).toMatchObject({ status: "failed" });
    await left.session.receive({ type: "shown" });
    expect(left.session.state).toMatchObject({ status: "failed" });
  });

  it("opens a file a link leads to at its view page, by the link rule, in a new window when asked", async () => {
    const { session, followLink } = sessionOver();
    await session.receive({ type: "link", href: "../my notes.md#next-steps", isNewWindow: false });
    await session.receive({ type: "link", href: "archive/", isNewWindow: true });
    expect(followLink.mock.calls).toEqual([
      ["/home/user/workspace/my%20notes.md?view#next-steps", false],
      ["/home/user/workspace/notes/archive/?view", true],
    ]);
  });

  it("follows a link to the web or another app's scheme by the link rule", async () => {
    const { session, followLink } = sessionOver();
    await session.receive({ type: "link", href: "https://example.com/docs", isNewWindow: false });
    await session.receive({ type: "link", href: "slack://open", isNewWindow: true });
    expect(followLink.mock.calls).toEqual([
      ["https://example.com/docs", false],
      ["slack://open", true],
    ]);
  });

  it("follows no link that leads nowhere", async () => {
    const { session, followLink } = sessionOver();
    await session.receive({ type: "link", href: "javascript:alert(1)", isNewWindow: false });
    await session.receive({ type: "link", href: "/__files/api/connections", isNewWindow: false });
    expect(followLink).not.toHaveBeenCalled();
  });
});
