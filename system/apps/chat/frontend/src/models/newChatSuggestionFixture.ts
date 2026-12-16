/** The new-chat suggestions for tests, as the chat app answers them (``GET /api/suggestions/new-chat``). */

import type { NewChatAnswer } from "./NewChatSuggestions";

export const BUILD_APP = { suggestion_id: "build_app", label: "Build an app", action: "build_app_request" };
export const CONNECT_DATA = {
  suggestion_id: "connect_data",
  label: "Connect your data",
  action: "connect_data_request",
};
export const PHONE = { suggestion_id: "phone_access", label: "Access Studio on mobile", action: "phone_access" };
export const NEW_CHAT = { suggestion_id: "new_chat", label: "Work in parallel", action: "new_chat_coach" };

/** What the chat app answers a workspace whose owner has done none of it: all four, in their fixed order. */
export const ALL_FOUR: NewChatAnswer = { suggestions: [BUILD_APP, CONNECT_DATA, PHONE, NEW_CHAT] };
