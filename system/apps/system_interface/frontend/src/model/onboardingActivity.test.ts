import { describe, expect, it } from "vitest";
import { onboardingActivityBody, pageActivityOf } from "./onboardingActivity";

describe("a page's onboarding report", () => {
  it("is read with the app of the window it came from, whatever the page says of itself", () => {
    expect(
      pageActivityOf({ kind: "checklist_item_clicked", itemId: "new_chat", isDone: true, app: "chat" }, "checklist"),
    ).toEqual({ kind: "checklist_item_clicked", app: "checklist", itemId: "new_chat", isDone: true });
    expect(pageActivityOf({ kind: "checklist_item_done", itemId: "build_app", app: "chat" }, "checklist")).toEqual({
      kind: "checklist_item_done",
      app: "checklist",
      itemId: "build_app",
    });
    expect(
      pageActivityOf({ kind: "getting_started_action", actionKind: "start_tile", actionKey: "routine" }, "start"),
    ).toEqual({ kind: "getting_started_action", app: "start", actionKind: "start_tile", actionKey: "routine" });
  });

  it("is dropped when it is of a kind this build does not know or misses a field", () => {
    expect(pageActivityOf({ kind: "page_scrolled" }, "start")).toBeNull();
    expect(pageActivityOf({ kind: "checklist_item_clicked", itemId: "tour" }, "checklist")).toBeNull();
    expect(pageActivityOf({ kind: "checklist_item_clicked", itemId: 3, isDone: false }, "checklist")).toBeNull();
    expect(pageActivityOf({ kind: "checklist_item_done" }, "checklist")).toBeNull();
    expect(pageActivityOf({ kind: "getting_started_action", actionKind: "start_tile" }, "start")).toBeNull();
  });
});

describe("the body of an onboarding report", () => {
  it("spells each kind's fields as the shell's route reads them, under the reporting client", () => {
    expect(onboardingActivityBody("c1", { kind: "tour_started", trigger: "auto", cardId: "agent" })).toEqual({
      kind: "tour_started",
      client_id: "c1",
      trigger: "auto",
      card_id: "agent",
    });
    expect(
      onboardingActivityBody("c1", { kind: "tour_card_shown", cardId: "agent", cardIndex: 0, cardCount: 10 }),
    ).toEqual({ kind: "tour_card_shown", client_id: "c1", card_id: "agent", card_index: 0, card_count: 10 });
    expect(onboardingActivityBody("c1", { kind: "tour_paused", cardId: "agent", resumeCardId: "workspace" })).toEqual({
      kind: "tour_paused",
      client_id: "c1",
      card_id: "agent",
      resume_card_id: "workspace",
    });
    expect(
      onboardingActivityBody("c1", {
        kind: "tour_ended",
        outcome: "exited",
        cardId: "share",
        cardIndex: 5,
        cardCount: 10,
      }),
    ).toEqual({
      kind: "tour_ended",
      client_id: "c1",
      outcome: "exited",
      card_id: "share",
      card_index: 5,
      card_count: 10,
    });
    expect(
      onboardingActivityBody("c1", {
        kind: "checklist_item_clicked",
        app: "checklist",
        itemId: "tour",
        isDone: false,
      }),
    ).toEqual({ kind: "checklist_item_clicked", client_id: "c1", app: "checklist", item_id: "tour", is_done: false });
    expect(onboardingActivityBody("c1", { kind: "checklist_item_done", app: "checklist", itemId: "tour" })).toEqual({
      kind: "checklist_item_done",
      client_id: "c1",
      app: "checklist",
      item_id: "tour",
    });
    expect(
      onboardingActivityBody("c1", {
        kind: "getting_started_action",
        app: "start",
        actionKind: "template_adopted",
        actionKey: "orchard",
      }),
    ).toEqual({
      kind: "getting_started_action",
      client_id: "c1",
      app: "start",
      action_kind: "template_adopted",
      action_key: "orchard",
    });
  });
});
