/** What the page's own URL asks of the viewer (docs/system/specs/screen/spec.md section 4.2). ``strip=off`` is an
 *  auth sandbox's sign-in frame, where the web client draws its own controls: it turns the control row into a small
 *  banner over the stage (the screencast alert and notices while they apply; the mute control only once the browser
 *  refused to play with sound), and it is the sign-in frame's mode for everything else the viewer does differently
 *  there (the picture anchored to the top, audio on from the start, the media held while the page is hidden, control
 *  taken at session start). A press or key on the stage while another session controls then takes control. Any
 *  other value, or none, keeps the strip. The gate's owner-token redirect keeps the rest of the query, so the
 *  parameter survives it. */

import type { ControlDocument } from "./state";
import { isUnclaimedHandoff } from "./state";

export const STRIP_PARAMETER = "strip";
export const STRIP_OFF = "off";

export interface ViewerOptions {
  /** Whether the control row is shown; without it the alert and the notices are a banner over the stage. */
  readonly isStripShown: boolean;
  /** Whether this viewer is the web client's sign-in frame on an auth sandbox (``strip=off``). */
  readonly isSignInFrame: boolean;
}

export function parseViewerOptions(search: string): ViewerOptions {
  const isSignInFrame = new URLSearchParams(search).get(STRIP_PARAMETER) === STRIP_OFF;
  return { isStripShown: !isSignInFrame, isSignInFrame };
}

/** Whether another human session holds control, which a stripless viewer takes at the user's first press or key:
 *  not this session, not an agent (its dim overlay offers Take control), and not a handoff any input claims. */
export function isHeldByAnotherSession(control: ControlDocument, ownSessionId: string | null): boolean {
  return (
    control.controller === "human" &&
    ownSessionId !== null &&
    !isUnclaimedHandoff(control) &&
    control.human_session_id !== ownSessionId
  );
}
