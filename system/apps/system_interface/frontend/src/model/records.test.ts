import { describe, expect, it } from "vitest";
import {
  parseBrowserClient,
  parseClientArrival,
  WireShapeError,
  isSamePlacement,
  isSameWindowPaths,
  parseAppRecord,
  parseAvatarCatalog,
  parseAvatarStatus,
  parseBubble,
  parseChatsActivity,
  parseClientRecord,
  parseClientRecords,
  parseDesktop,
  parseInventory,
  parseLayout,
  parseOwnerLayout,
  parseMessageRelay,
  parsePersonShortcuts,
  parsePresentUsers,
  parseRoster,
  parseShortcutsByPerson,
  parseWallpaperListings,
  shortcutKey,
  STANDARD_WINDOW_SETTINGS,
} from "./records";

const SHORTCUT_WIRE = {
  target: { kind: "launch", app: "docs", launch: "new" },
  mode: "new",
  cell: { column: 0, row: 0 },
  app_display_name: "Docs",
  launch_label: "New doc",
};

const DESKTOP_WIRE = {
  id: "home",
  name: "Home",
  color: "#2f6b4f",
  glyph: 0,
  wallpaper: { kind: "bundled", name: "dawn" },
  windows: [
    {
      id: "win-0123456789abcdef",
      app: "docs",
      path: "/?doc=1",
      title: "Plan",
      opened_at: "2026-09-19T14:11:02.824Z",
    },
  ],
};

describe("parseDesktop", () => {
  it("reads the contract's desktop object", () => {
    const desktop = parseDesktop(DESKTOP_WIRE);
    expect(desktop.wallpaper).toEqual({ kind: "bundled", name: "dawn" });
    expect(desktop.windows[0].path).toBe("/?doc=1");
  });

  it("keeps no shortcuts, which belong to a person rather than to a desktop", () => {
    // The list an older shell sent with each desktop is not read.
    expect(parseDesktop({ ...DESKTOP_WIRE, shortcuts: [SHORTCUT_WIRE] })).not.toHaveProperty("shortcuts");
  });

  it("reads a V1 window record with the pin fields defaulted, and a pinned window's own", () => {
    const desktop = parseDesktop(DESKTOP_WIRE);
    expect(desktop.windows[0].is_pinned).toBe(false);
    expect(desktop.windows[0].scope).toBe("linked");
    const pinned = parseDesktop({
      ...DESKTOP_WIRE,
      windows: [{ ...DESKTOP_WIRE.windows[0], is_pinned: true, scope: "independent" }],
    });
    expect(pinned.windows[0].is_pinned).toBe(true);
    expect(pinned.windows[0].scope).toBe("independent");
    expect(() =>
      parseDesktop({ ...DESKTOP_WIRE, windows: [{ ...DESKTOP_WIRE.windows[0], scope: "personal" }] }),
    ).toThrow(WireShapeError);
  });

  it("reads the desktop's own theme, absent or null as none, and refuses any other value", () => {
    expect(parseDesktop(DESKTOP_WIRE).theme).toBeNull();
    expect(parseDesktop({ ...DESKTOP_WIRE, theme: null }).theme).toBeNull();
    expect(parseDesktop({ ...DESKTOP_WIRE, theme: "mac-classic" }).theme).toBe("mac-classic");
    expect(() => parseDesktop({ ...DESKTOP_WIRE, theme: 7 })).toThrow(WireShapeError);
  });

  it("reads the owner, absent or null for the workspace owner's and a key for a visitor's", () => {
    expect(parseDesktop(DESKTOP_WIRE).owner).toBeNull();
    expect(parseDesktop({ ...DESKTOP_WIRE, owner: null }).owner).toBeNull();
    expect(parseDesktop({ ...DESKTOP_WIRE, owner: "user:user-alice-0001" }).owner).toBe("user:user-alice-0001");
    expect(() => parseDesktop({ ...DESKTOP_WIRE, owner: 7 })).toThrow(WireShapeError);
  });

  it("reads a null wallpaper and refuses a desktop of the wrong shape", () => {
    expect(parseDesktop({ ...DESKTOP_WIRE, wallpaper: null }).wallpaper).toBeNull();
    expect(() => parseDesktop({ ...DESKTOP_WIRE, windows: "none" })).toThrow(WireShapeError);
    expect(() => parseDesktop([])).toThrow(WireShapeError);
  });
});

describe("parseClientArrival", () => {
  it("reads the arrival with and without a seeded desktop, and refuses the wrong shape", () => {
    const plain = parseClientArrival({
      client_id: "c1",
      desktop_id: "home",
      created_desktop: null,
      replaced_desktop_name: null,
    });
    expect(plain).toEqual({ client_id: "c1", desktop_id: "home", created_desktop: null, replaced_desktop_name: null });
    const seeded = parseClientArrival({
      client_id: "c1",
      desktop_id: "alice",
      created_desktop: { ...DESKTOP_WIRE, id: "alice", name: "Alice" },
      replaced_desktop_name: "Alice",
    });
    expect(seeded.created_desktop?.name).toBe("Alice");
    expect(seeded.replaced_desktop_name).toBe("Alice");
    expect(
      parseClientArrival({ client_id: "c1", desktop_id: null, created_desktop: null, replaced_desktop_name: null })
        .desktop_id,
    ).toBeNull();
    expect(() => parseClientArrival({ desktop_id: 7 })).toThrow(WireShapeError);
  });
});

describe("parseBrowserClient", () => {
  it("reads the client the shell names, and refuses an answer that names none", () => {
    expect(parseBrowserClient({ client_id: "c1" })).toBe("c1");
    expect(() => parseBrowserClient({})).toThrow(WireShapeError);
    expect(() => parseBrowserClient({ client_id: 7 })).toThrow(WireShapeError);
  });
});

describe("parseMessageRelay", () => {
  it("reads a shown page's window and its wait for a desktop window, a posted message as neither, and refuses the wrong shape", () => {
    const relay = parseMessageRelay({
      type: "open:file",
      deliveries: [
        { app: "logger", status: 200, detail: "", shown: null, has_no_desktop_window: null, window_id: null },
        { app: "files", status: 200, detail: "", shown: "opened", has_no_desktop_window: true, window_id: "win-1" },
      ],
      detail: null,
    });
    expect(relay.deliveries).toEqual([
      { app: "logger", window_id: null, has_no_desktop_window: false },
      { app: "files", window_id: "win-1", has_no_desktop_window: true },
    ]);
    expect(() => parseMessageRelay({ type: "open:file" })).toThrow(WireShapeError);
  });
});

describe("parseLayout", () => {
  it("reads the placements back to front with their stamp", () => {
    const layout = parseLayout({
      version: 1,
      updated_at: "2026-09-19T14:12:40.001Z",
      placements: [
        {
          window_id: "win-1",
          frame: { x: 0.05, y: 0.06, width: 0.6, height: 0.7 },
          state: "NORMAL",
          is_minimized: false,
        },
      ],
    });
    expect(layout.updated_at).toBe("2026-09-19T14:12:40.001Z");
    expect(layout.placements[0].state).toBe("NORMAL");
    // A placement without ``is_detached`` (a file from before the flag) reads as attached, and the flag is
    // part of what tells two placements apart.
    expect(layout.placements[0].is_detached).toBe(false);
    const detached = parseLayout({
      version: 1,
      updated_at: null,
      placements: [{ ...layout.placements[0], is_detached: true }],
    }).placements[0];
    expect(detached.is_detached).toBe(true);
    expect(isSamePlacement(layout.placements[0], detached)).toBe(false);
    expect(isSamePlacement(layout.placements[0], { ...detached, is_detached: false })).toBe(true);
    // A layout with no ``window_paths`` (the save route's echo) reads as one with none.
    expect(parseLayout({ version: 1, updated_at: null, placements: [] })).toEqual({
      updated_at: null,
      placements: [],
      window_paths: {},
    });
  });

  it("reads the owner-layout answer's viewport beside the layout, absent or null as none", () => {
    const raw = { version: 1, updated_at: null, placements: [], window_paths: {} };
    expect(parseOwnerLayout({ ...raw, viewport: { width: 1920, height: 1017.5 } })).toEqual({
      layout: { updated_at: null, placements: [], window_paths: {} },
      viewport: { width: 1920, height: 1017.5 },
    });
    expect(parseOwnerLayout({ ...raw, viewport: null }).viewport).toBeNull();
    expect(parseOwnerLayout(raw).viewport).toBeNull();
    expect(() => parseOwnerLayout({ ...raw, viewport: { width: "wide" } })).toThrow(/viewport\.width/);
  });

  it("reads the client's stored paths for independent windows, and tells two sets apart", () => {
    const layout = parseLayout({
      version: 1,
      updated_at: null,
      placements: [],
      window_paths: { "win-1": { path: "/?doc=2", title: "Second" } },
    });
    expect(layout.window_paths).toEqual({ "win-1": { path: "/?doc=2", title: "Second" } });
    expect(() => parseLayout({ updated_at: null, placements: [], window_paths: { "win-1": { path: 3 } } })).toThrow(
      WireShapeError,
    );
    expect(isSameWindowPaths(layout.window_paths, { "win-1": { path: "/?doc=2", title: "Second" } })).toBe(true);
    expect(isSameWindowPaths(layout.window_paths, { "win-1": { path: "/?doc=2", title: "Other" } })).toBe(false);
    expect(isSameWindowPaths(layout.window_paths, {})).toBe(false);
    expect(isSameWindowPaths({}, {})).toBe(true);
  });

  it("refuses a placement in an unknown state", () => {
    expect(() =>
      parseLayout({
        updated_at: null,
        placements: [
          { window_id: "win-1", frame: { x: 0, y: 0, width: 1, height: 1 }, state: "TILED", is_minimized: false },
        ],
      }),
    ).toThrow(WireShapeError);
  });
});

describe("parseAppRecord", () => {
  it("reads the app object with its launch paths and defaults the optional fields", () => {
    const app = parseAppRecord({
      name: "docs",
      url: "http://127.0.0.1:1",
      launch_paths: [{ id: "new", label: "New docs", path: "/new", params: ["message"] }],
      default_shortcuts: [{ action: "new", launch: "new", mode: "new" }],
      launcher_rank: 10,
      is_running: true,
    });
    expect(app.display_name).toBe("docs");
    expect(app.icon).toBe("");
    expect(app.launch_paths[0].params).toEqual(["message"]);
    // A launch path without a method, presets, or text params is a GET taking no text.
    expect(app.launch_paths[0].method).toBe("GET");
    expect(app.launch_paths[0].presets).toEqual({});
    expect(app.launch_paths[0].text_param).toBeNull();
    expect(app.launch_paths[0].draft_param).toBeNull();
    expect(app.default_shortcuts).toEqual([{ launch: "new", mode: "new" }]);
    expect(app.launcher_rank).toBe(10);
    expect(app.critical).toBe(false);
    expect(app.stop_when_no_windows).toBe(false);
    expect(app.uses_microphone).toBe(false);
    expect(app.system).toBe(false);
    expect(app.pin).toBeNull();
    expect(app.window).toEqual(STANDARD_WINDOW_SETTINGS);
    const bare = parseAppRecord({ name: "docs", url: "http://127.0.0.1:1", stop_when_no_windows: true });
    expect(bare.stop_when_no_windows).toBe(true);
    expect(bare.default_shortcuts).toEqual([]);
    expect(parseAppRecord({ name: "docs", url: "http://127.0.0.1:1", uses_microphone: true }).uses_microphone).toBe(
      true,
    );
    expect(parseAppRecord({ name: "docs", url: "http://127.0.0.1:1", system: true }).system).toBe(true);
  });

  it("reads a POST launch path with its presets and draft param, and refuses a method or a preset off the wire's shape", () => {
    const wire = { name: "docs", url: "http://127.0.0.1:1" };
    const drafting = {
      id: "draft",
      label: "Draft into docs",
      path: "/api/intake",
      method: "POST",
      params: ["message"],
      presets: { target: "current_chat", is_draft: "true" },
      draft_param: "message",
    };
    const app = parseAppRecord({ ...wire, launch_paths: [drafting] });
    expect(app.launch_paths[0]).toEqual({ ...drafting, mention_param: null, text_param: null, app_params: null });
    expect(() => parseAppRecord({ ...wire, launch_paths: [{ ...drafting, method: "PUT" }] })).toThrow(WireShapeError);
    expect(() => parseAppRecord({ ...wire, launch_paths: [{ ...drafting, presets: { is_draft: true } }] })).toThrow(
      WireShapeError,
    );
  });

  it("reads an app's pin and refuses one outside the vocabularies", () => {
    const wire = { name: "docs", url: "http://127.0.0.1:1" };
    const pinned = parseAppRecord({
      ...wire,
      pin: { path: "/", style: "avatar", scope: "independent", default_mode: "floating" },
    });
    expect(pinned.pin).toEqual({ path: "/", style: "avatar", scope: "independent", default_mode: "floating" });
    expect(() =>
      parseAppRecord({ ...wire, pin: { path: "/", style: "dot", scope: "linked", default_mode: "bar" } }),
    ).toThrow(WireShapeError);
  });

  it("reads an app's window settings, absent as the standard window's, and refuses one outside the vocabulary", () => {
    const wire = { name: "checklist", url: "http://127.0.0.1:1" };
    expect(parseAppRecord(wire).window).toEqual({
      title_bar: "standard",
      can_maximize: true,
      fits_content_height: false,
      opens_at: "cascade",
      open_width: null,
      open_height: null,
    });
    const standard = STANDARD_WINDOW_SETTINGS;
    for (const window of [
      { ...standard, title_bar: "compact" },
      { ...standard, title_bar: "preview" },
      { ...standard, can_maximize: false },
      { ...standard, fits_content_height: true },
      { ...standard, opens_at: "bottom_left" },
      { ...standard, open_width: 260 },
      { ...standard, open_height: 220 },
    ]) {
      expect(parseAppRecord({ ...wire, window }).window).toEqual(window);
    }
    for (const window of [
      null,
      "compact",
      { ...standard, title_bar: "tall" },
      { ...standard, can_maximize: "no" },
      { ...standard, fits_content_height: "yes" },
      { ...standard, opens_at: "top_right" },
      { ...standard, open_width: "260" },
      { ...standard, open_height: true },
      { title_bar: "compact", can_maximize: true },
    ]) {
      expect(() => parseAppRecord({ ...wire, window }), JSON.stringify(window)).toThrow(WireShapeError);
    }
  });

  it("reads several shortcuts and a null rank", () => {
    const app = parseAppRecord({
      name: "files",
      url: "http://127.0.0.1:2",
      default_shortcuts: [
        { launch: "new", mode: "focus" },
        { launch: "recent", mode: "new" },
      ],
      launcher_rank: null,
    });
    expect(app.default_shortcuts).toEqual([
      { launch: "new", mode: "focus" },
      { launch: "recent", mode: "new" },
    ]);
    expect(app.launcher_rank).toBeNull();
    expect(app.launch_paths).toEqual([]);
  });
});

const PRESENT_USER_WIRE = {
  user_id: "user-owner-9c21",
  email: "owner@example.com",
  display_name: null,
  profile_picture_url: "https://accounts.example.com/users/user-owner-9c21/profile-picture/9a7b",
  owner: true,
  first_seen: "2026-09-19T10:00:00.000000000Z",
  last_seen: "2026-09-19T10:00:30.000000000Z",
};

describe("parsePresentUsers", () => {
  it("reads the contract's user objects, a missing name or profile picture as null", () => {
    expect(parsePresentUsers([PRESENT_USER_WIRE])).toEqual([PRESENT_USER_WIRE]);
    const { display_name: _name, profile_picture_url: _picture, ...nameless } = PRESENT_USER_WIRE;
    expect(parsePresentUsers([nameless])).toEqual([
      { ...PRESENT_USER_WIRE, display_name: null, profile_picture_url: null },
    ]);
    expect(parsePresentUsers([])).toEqual([]);
  });

  it("refuses a user without an email or with a non-boolean owner, and a `users` that is not a list", () => {
    expect(() => parsePresentUsers([{ ...PRESENT_USER_WIRE, email: undefined }])).toThrow(WireShapeError);
    expect(() => parsePresentUsers([{ ...PRESENT_USER_WIRE, owner: "yes" }])).toThrow(WireShapeError);
    expect(() => parsePresentUsers({ users: [] })).toThrow(WireShapeError);
  });
});

describe("parseInventory", () => {
  it("reads the desktops, the shortcuts, the apps, and the clients, and leaves the agent's fields aside", () => {
    const inventory = parseInventory({
      is_preview: false,
      desktops: [DESKTOP_WIRE],
      shortcuts: { owner: [SHORTCUT_WIRE], "user:user-bob-4471": [] },
      apps: [{ name: "docs", url: "http://127.0.0.1:7001" }],
      clients: [{ id: "c1", active_desktop: "home", last_seen: "now", is_connected: true, shown: ["win-1"] }],
    });
    expect(inventory.desktops.map((desktop) => desktop.id)).toEqual(["home"]);
    expect(inventory.shortcuts).toEqual({ owner: [SHORTCUT_WIRE], "user:user-bob-4471": [] });
    expect(inventory.apps.map((app) => app.name)).toEqual(["docs"]);
    expect(inventory.clients.map((client) => client.id)).toEqual(["c1"]);
    expect(inventory).not.toHaveProperty("is_preview");
  });

  it("refuses a document missing any of the three lists or the shortcuts", () => {
    expect(() => parseInventory({ desktops: [], shortcuts: {}, apps: [] })).toThrow(WireShapeError);
    expect(() => parseInventory({ desktops: [], shortcuts: {}, clients: [] })).toThrow(WireShapeError);
    expect(() => parseInventory({ desktops: [], apps: [], clients: [] })).toThrow(WireShapeError);
    expect(() => parseInventory([])).toThrow(WireShapeError);
  });
});

describe("a person's shortcuts", () => {
  it("reads every person's list by their key", () => {
    expect(parseShortcutsByPerson({})).toEqual({});
    const shortcuts = parseShortcutsByPerson({ owner: [SHORTCUT_WIRE], "user:user-bob-4471": [] });
    expect(Object.keys(shortcuts)).toEqual(["owner", "user:user-bob-4471"]);
    expect(shortcuts.owner[0]).toEqual({
      target: { kind: "launch", app: "docs", launch: "new" },
      mode: "new",
      cell: { column: 0, row: 0 },
      app_display_name: "Docs",
      launch_label: "New doc",
    });
  });

  it("reads a shortcut the shell never knew the names of with none", () => {
    const { app_display_name: _name, launch_label: _label, ...unnamed } = SHORTCUT_WIRE;
    expect(parseShortcutsByPerson({ owner: [unnamed] }).owner).toEqual([
      { ...unnamed, app_display_name: null, launch_label: null },
    ]);
    expect(() => parseShortcutsByPerson({ owner: [{ ...unnamed, launch_label: 3 }] })).toThrow(WireShapeError);
  });

  it("refuses a map that is not one, a list that is not one, and a malformed shortcut", () => {
    expect(() => parseShortcutsByPerson([SHORTCUT_WIRE])).toThrow(WireShapeError);
    expect(() => parseShortcutsByPerson(undefined)).toThrow(WireShapeError);
    expect(() => parseShortcutsByPerson({ owner: SHORTCUT_WIRE })).toThrow(WireShapeError);
    expect(() => parseShortcutsByPerson({ owner: [{ ...SHORTCUT_WIRE, mode: "sideways" }] })).toThrow(WireShapeError);
  });

  it("reads an edit's answer: the person the shell edited and their list after it", () => {
    expect(parsePersonShortcuts({ person: "user:user-bob-4471", shortcuts: [SHORTCUT_WIRE] })).toEqual({
      person: "user:user-bob-4471",
      shortcuts: [SHORTCUT_WIRE],
    });
    expect(() => parsePersonShortcuts({ shortcuts: [] })).toThrow(WireShapeError);
    expect(() => parsePersonShortcuts({ person: "owner" })).toThrow(WireShapeError);
  });
});

describe("the small helpers", () => {
  it("read a client, spell a shortcut key, and compare frames", () => {
    expect(parseClientRecord({ id: "c1", active_desktop: null, last_seen: "now", is_connected: true })).toEqual({
      id: "c1",
      active_desktop: null,
      last_seen: "now",
      is_connected: true,
      entries: {},
      shown_history: [],
      desktop_revision: 0,
      participant: null,
      shown: [],
      viewport: null,
    });
    expect(
      parseClientRecord({
        id: "c1",
        active_desktop: "home",
        last_seen: "now",
        is_connected: true,
        participant: "user:user-bob-4471",
        shown: ["win-2", "win-1"],
        viewport: { width: 1440, height: 823.5 },
      }),
    ).toMatchObject({
      participant: "user:user-bob-4471",
      shown: ["win-2", "win-1"],
      viewport: { width: 1440, height: 823.5 },
    });
    expect(
      parseClientRecord({
        id: "c1",
        active_desktop: null,
        last_seen: "now",
        is_connected: true,
        shown_history: ["win-1", "home"],
      }).shown_history,
    ).toEqual(["win-1", "home"]);
    expect(() =>
      parseClientRecord({ id: "c1", active_desktop: null, last_seen: "now", is_connected: true, shown_history: [3] }),
    ).toThrow(WireShapeError);
    expect(
      parseClientRecord({
        id: "c1",
        active_desktop: null,
        last_seen: "now",
        is_connected: true,
        entries: { docs: { mode: "floating", style: "avatar", position: { x: 0.9, y: 0.85 } } },
      }).entries,
    ).toEqual({
      docs: { mode: "floating", style: "avatar", position: { x: 0.9, y: 0.85 }, is_window_shown: true },
    });
    expect(() =>
      parseClientRecord({
        id: "c1",
        active_desktop: null,
        last_seen: "now",
        is_connected: true,
        entries: { docs: { mode: "hidden", style: "plain", position: null } },
      }),
    ).toThrow(WireShapeError);
    expect(shortcutKey("docs", "new")).toBe("docs:new");
  });

  it("reads the avatar status and catalog, refusing a mood outside the vocabulary", () => {
    expect(parseAvatarStatus({ mood: "working", is_stale: true })).toEqual({ mood: "working", is_stale: true });
    expect(() => parseAvatarStatus({ mood: "listening", is_stale: false })).toThrow(WireShapeError);
    expect(
      parseAvatarCatalog({
        designs: [
          { id: "gummy-seal", label: "Gummy seal", source_path: null },
          { id: "mine", label: "Mine", source_path: "/tmp/mine.svg" },
        ],
        selected: "mine",
        default: "gummy-seal",
      }),
    ).toEqual({
      designs: [
        { id: "gummy-seal", label: "Gummy seal", source_path: null },
        { id: "mine", label: "Mine", source_path: "/tmp/mine.svg" },
      ],
      selected: "mine",
      default: "gummy-seal",
    });
    expect(() => parseAvatarCatalog({ designs: [], selected: "x" })).toThrow(WireShapeError);
  });

  it("refuses a clients or wallpapers document missing its list instead of reading it as empty", () => {
    expect(parseClientRecords([])).toEqual([]);
    expect(() => parseClientRecords(undefined)).toThrow(WireShapeError);
    expect(parseWallpaperListings([{ kind: "bundled", name: "dawn", url: "/wallpapers/bundled/dawn" }])).toHaveLength(
      1,
    );
    expect(() => parseWallpaperListings({})).toThrow(WireShapeError);
  });
});

describe("the tray's records (the multiplayer spec)", () => {
  it("reads the roster, what every chat is doing, and a bubble, refusing an unknown kind or status", () => {
    const participant = {
      key: "user:user-bob-4471",
      kind: "person",
      display_name: "Bob",
      profile_picture_url: null,
      email: "bob@example.com",
      handle: "Bob",
      color: "#3b5ba9",
      is_owner: false,
      is_connected: true,
      last_seen: "2026-10-25T11:00:00Z",
      last_input_at: null,
      is_admitted_by_domain: false,
    };
    expect(parseRoster([participant])).toEqual([participant]);
    expect(() => parseRoster([{ ...participant, kind: "ghost" }])).toThrow(WireShapeError);
    expect(() => parseRoster([{ ...participant, is_connected: "yes" }])).toThrow(WireShapeError);
    expect(parseChatsActivity([{ chat_id: "agent-1", title: "Main chat", status: "working", kind: "agent" }])).toEqual(
      [{ chat_id: "agent-1", title: "Main chat", status: "working", kind: "agent" }],
    );
    expect(() => parseChatsActivity([{ chat_id: "agent-1", title: "x", status: "napping", kind: "agent" }])).toThrow(
      WireShapeError,
    );
    expect(() => parseChatsActivity([{ chat_id: "agent-1", title: "x", status: "idle", kind: "voice" }])).toThrow(
      WireShapeError,
    );
    expect(
      parseBubble({
        type: "bubble",
        speaker: "user:user-bob-4471",
        chat_id: "agent-2",
        chat_title: "Lounge",
        text: "hi",
        message_id: "m-1",
        mentions: ["user:user-josh-0001"],
        kind: "message",
      }),
    ).toEqual({
      speaker: "user:user-bob-4471",
      chat_id: "agent-2",
      chat_title: "Lounge",
      text: "hi",
      message_id: "m-1",
      mentions: ["user:user-josh-0001"],
      kind: "message",
    });
    expect(() =>
      parseBubble({
        speaker: "workspace-agent",
        chat_id: "agent-2",
        chat_title: "",
        text: "hi",
        message_id: "m",
        mentions: [],
        kind: "shout",
      }),
    ).toThrow(WireShapeError);
    expect(() =>
      parseBubble({
        speaker: "user:x",
        chat_id: "agent-2",
        chat_title: "",
        text: "hi",
        message_id: "m",
        mentions: [7],
        kind: "message",
      }),
    ).toThrow(WireShapeError);
    const mentioning = { id: "lounge", label: "Lounge", path: "/x", mention_param: "message" };
    expect(
      parseAppRecord({ name: "chat", url: "http://127.0.0.1:1", launch_paths: [mentioning] }).launch_paths[0]
        .mention_param,
    ).toBe("message");
    const aboutAnApp = {
      id: "app-chat",
      label: "Chat about this app",
      path: "/x",
      app_params: { name: "app", display_name: "app_display_name" },
    };
    expect(
      parseAppRecord({ name: "chat", url: "http://127.0.0.1:1", launch_paths: [aboutAnApp] }).launch_paths[0]
        .app_params,
    ).toEqual({ name: "app", display_name: "app_display_name" });
    expect(() =>
      parseAppRecord({
        name: "chat",
        url: "http://127.0.0.1:1",
        launch_paths: [{ ...aboutAnApp, app_params: { name: "app" } }],
      }),
    ).toThrow(WireShapeError);
  });
});
