/**
 * The line a person sees once the share gateway no longer holds their session (`model/sessionExpiry.ts`), at the
 * top of the page beside the other banners, where no window covers it. Its button reloads the page, which the
 * gateway sends through sign-in and back to the same address. Nothing reloads by itself, and the line goes away
 * if the session comes back without it.
 *
 * The region is drawn empty until then, so a screen reader that already knows it announces the line when it
 * arrives.
 */

import m from "mithril";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { bannerClass } from "@imbue/workspace-ui/src/components/notice";
import { isSessionExpired } from "../model/sessionExpiry";
import { reloadInterface } from "../reload";

export const SESSION_EXPIRED_TEXT = "Your session expired. Sign in again to keep working.";
export const SESSION_EXPIRED_ACTION = "Sign in again";

export interface SessionExpiredNoticeAttrs {
  readonly isExpired: boolean;
  readonly onSignIn: () => void;
}

export const SessionExpiredNotice: m.Component<SessionExpiredNoticeAttrs> = {
  view(vnode) {
    const { isExpired, onSignIn } = vnode.attrs;
    return m(
      "div",
      { role: "alert", class: "session-expired-region flex-none" },
      isExpired
        ? m("div", { class: `${bannerClass("session-expired-notice", "warning")} m-2 justify-between` }, [
            m("span", { class: "session-expired-notice-text min-w-0" }, SESSION_EXPIRED_TEXT),
            m(
              Button,
              {
                sm: true,
                touch: "auto",
                variant: "primary",
                extra: "session-expired-sign-in flex-none",
                onclick: onSignIn,
              },
              SESSION_EXPIRED_ACTION,
            ),
          ])
        : null,
    );
  },
};

/** The notice as the layouts draw it: up while this page's session is gone, its button reloading the page. */
export function sessionExpiredNotice(): m.Vnode<SessionExpiredNoticeAttrs> {
  return m(SessionExpiredNotice, { isExpired: isSessionExpired(), onSignIn: reloadInterface });
}
