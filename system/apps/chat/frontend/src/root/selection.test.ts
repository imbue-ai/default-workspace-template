import { describe, expect, it } from "vitest";
import {
  firstRunClientIdFromSearch,
  intakeTokenFromSearch,
  isFirstRunProvidersViewRequested,
  isNewChatPointerRequested,
  isProviderChooserRequested,
  rootPathFor,
  selectionFromSearch,
  slotFill,
} from "./selection";
import type { SlotState } from "./selection";

describe("selection", () => {
  it("reads the selected chat off the query and refuses an id that cannot be a chat's", () => {
    expect(selectionFromSearch("?chat=agent-0123abc")).toBe("agent-0123abc");
    expect(selectionFromSearch("?chat=not%20an%20id")).toBeNull();
    expect(selectionFromSearch("")).toBeNull();
  });

  it("reads the pending intake's token beside the selection, null for none", () => {
    expect(intakeTokenFromSearch("?chat=agent-1&intake=tok-1")).toBe("tok-1");
    expect(intakeTokenFromSearch("?intake=tok-2")).toBe("tok-2");
    expect(intakeTokenFromSearch("?chat=agent-1")).toBeNull();
    expect(intakeTokenFromSearch("?intake=")).toBeNull();
    expect(intakeTokenFromSearch("")).toBeNull();
  });

  it("reads a request to open the provider chooser, and writes the selection back without it", () => {
    const search = "?chat=agent-0123abc&open=providers";
    expect(isProviderChooserRequested(search)).toBe(true);
    expect(isProviderChooserRequested("?open=providers")).toBe(true);
    expect(isProviderChooserRequested("?open=settings")).toBe(false);
    expect(isProviderChooserRequested("?chat=agent-0123abc")).toBe(false);
    // The path the root reports and writes into its own URL drops the request, so it is honored once.
    expect(rootPathFor(selectionFromSearch(search))).toBe("/?chat=agent-0123abc");
  });

  it("reads a request for the New chat pointer, which names no chat and is dropped from the path written back", () => {
    expect(isNewChatPointerRequested("?open=new-chat-pointer")).toBe(true);
    expect(isNewChatPointerRequested("?chat=agent-0123abc&open=new-chat-pointer")).toBe(true);
    expect(isNewChatPointerRequested("?open=providers")).toBe(false);
    expect(isNewChatPointerRequested("")).toBe(false);
    expect(selectionFromSearch("?open=new-chat-pointer")).toBeNull();
    expect(rootPathFor(selectionFromSearch("?chat=agent-0123abc&open=new-chat-pointer"))).toBe("/?chat=agent-0123abc");
  });

  it("reads the client the shell framed the first run's provider page for, empty when the URL names none", () => {
    expect(firstRunClientIdFromSearch("?view=first-run&client_id=client-1")).toBe("client-1");
    expect(isFirstRunProvidersViewRequested("?view=first-run&client_id=client-1")).toBe(true);
    expect(firstRunClientIdFromSearch("?view=first-run")).toBe("");
    expect(firstRunClientIdFromSearch("")).toBe("");
  });

  it("writes the selection back as the root's path, with no token", () => {
    expect(rootPathFor("agent-0123abc")).toBe("/?chat=agent-0123abc");
    expect(rootPathFor(null)).toBe("/");
  });
});

describe("slotFill", () => {
  const empty: SlotState = {
    selectedChatId: null,
    chatIds: [],
    isChatListKnown: true,
    isChoosing: false,
    isCompact: false,
    isShown: true,
    isDeletePending: false,
    canStartNew: true,
  };

  it("asks for no new chat while a delete is on its way, and still shows a chat that is listed", () => {
    expect(slotFill({ ...empty, isDeletePending: true })).toEqual({ kind: "keep" });
    expect(slotFill({ ...empty, isDeletePending: true, chatIds: ["agent-1"] })).toEqual({
      kind: "select",
      chatId: "agent-1",
    });
  });

  it("shows the head of the list (the main chat, else the most recent) when nothing is selected", () => {
    expect(slotFill({ ...empty, chatIds: ["agent-welcome", "agent-new", "agent-old"] })).toEqual({
      kind: "select",
      chatId: "agent-welcome",
    });
  });

  it("opens a new chat when there are none, but only while the list is on screen", () => {
    expect(slotFill(empty)).toEqual({ kind: "open_new" });
    expect(slotFill({ ...empty, isShown: false })).toEqual({ kind: "keep" });
  });

  it("opens no new chat while nothing is signed in, or a sign-in waits to start the chat still to come", () => {
    expect(slotFill({ ...empty, canStartNew: false })).toEqual({ kind: "keep" });
    // Listed chats are still shown: only the empty-list chat waits for an account.
    expect(slotFill({ ...empty, canStartNew: false, chatIds: ["agent-welcome"] })).toEqual({
      kind: "select",
      chatId: "agent-welcome",
    });
  });

  it("keeps what is shown: a selection, a list not read yet, a choice in progress, and the phone list", () => {
    expect(slotFill({ ...empty, selectedChatId: "agent-a", chatIds: ["agent-b"] })).toEqual({ kind: "keep" });
    expect(slotFill({ ...empty, isChatListKnown: false })).toEqual({ kind: "keep" });
    expect(slotFill({ ...empty, isChoosing: true, chatIds: ["agent-b"] })).toEqual({ kind: "keep" });
    expect(slotFill({ ...empty, isCompact: true, chatIds: ["agent-b"] })).toEqual({ kind: "keep" });
  });
});
