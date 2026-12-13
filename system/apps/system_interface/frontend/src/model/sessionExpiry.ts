/**
 * Whether the share gateway still holds a session for the person at this page.
 *
 * Someone who opens a share link directly is admitted by the gateway's own session cookie
 * (`system/services/share_gateway/README.md`, "The session"). Once that session is gone the gateway answers every
 * request of the page with 401 and refuses the socket's upgrade, which a browser reports only as a socket that
 * failed, so the page would sit there doing nothing. This module notices, and `views/SessionExpiredNotice.ts` says
 * so with a button that reloads the page: the gateway sends a page load through sign-in and back to the same
 * address.
 *
 * It hears of trouble from the shell's socket (attempts that fail in a row) and from the presence heartbeat (a 401),
 * and settles what the trouble is by asking the gateway's `/_health` at the page's own origin, which answers 204 to
 * a browser with no session and 200 to one with a session. Any other answer, or none in time, is a network that is
 * down, a workspace that is stopped or a gateway that is restarting, and says nothing about the session. Each trouble
 * report asks at most once, and no sooner after the last ask than a gap that doubles up to a minute. A socket that
 * opens or a heartbeat that is answered means the session works, which takes the notice down again.
 *
 * Only a page that is the browser's own, reached through the gateway, is watched (`isGatewayVisitPage`): under the
 * Imbue Studio chrome the chrome signs the frame in again itself, and a reload inside its frame would land on a
 * sign-in page that refuses to be framed; and the Imbue Studio app's local forward has no gateway session to lose.
 */

/** What the gateway says of the session of the browser that asked. */
export type GatewaySessionState = "signed-in" | "signed-out" | "unknown";

/** How many socket attempts in a row must fail before the gateway is asked: one failure is an ordinary drop. */
export const SOCKET_FAILURES_BEFORE_PROBE = 2;
export const PROBE_BASE_GAP_MS = 5_000;
export const PROBE_MAX_GAP_MS = 60_000;
/** How long the gateway has to answer: an ask that never ended would hold back every later one. */
export const PROBE_DEADLINE_MS = 10_000;

const GATEWAY_HEALTH_PATH = "/_health";
const HTTP_OK = 200;
const HTTP_NO_CONTENT = 204;
const HTTP_UNAUTHORIZED = 401;

export interface SessionWatchDeps {
  readonly probe: () => Promise<GatewaySessionState>;
  /** A clock in milliseconds, for the gap between two asks. */
  readonly now: () => number;
  /** Called whenever `isSessionExpired` changes. */
  readonly onChange: () => void;
}

let deps: SessionWatchDeps | null = null;
let isExpired = false;
let failedSocketAttempts = 0;
let isProbing = false;
let probeGapMs = PROBE_BASE_GAP_MS;
let nextProbeAt = 0;
// Counts the signs that the session works, so an ask that one of them overtook is not believed.
let workingSigns = 0;

/** Whether the page at `location` is one a person opened through the share gateway as the browser's own page. */
export function isGatewayVisitPage(
  location: Pick<Location, "protocol" | "hostname">,
  isFramed: boolean,
  isSoloWindow: boolean,
): boolean {
  // A pulled-out window's page exists only under the Imbue Studio app, framed or not.
  if (isFramed || isSoloWindow) return false;
  // The gateway serves TLS on the share's domain; the local forward serves plain http on a loopback host.
  if (location.protocol !== "https:") return false;
  const hostname = location.hostname;
  return !(
    hostname === "localhost" ||
    hostname.endsWith(".localhost") ||
    hostname === "127.0.0.1" ||
    hostname === "[::1]"
  );
}

/** Ask the gateway at this page's origin whether the browser holds a session. Never rejects. */
export async function probeGatewaySession(): Promise<GatewaySessionState> {
  let response: Response;
  try {
    response = await fetch(GATEWAY_HEALTH_PATH, {
      cache: "no-store",
      credentials: "same-origin",
      signal: AbortSignal.timeout(PROBE_DEADLINE_MS),
    });
  } catch (e) {
    console.warn("[si-session] could not ask the gateway", e);
    return "unknown";
  }
  if (response.status === HTTP_NO_CONTENT) return "signed-out";
  if (response.status !== HTTP_OK) return "unknown";
  const body = (await response.json().catch((e: unknown) => {
    console.warn("[si-session] the gateway's answer was not JSON", e);
    return null;
  })) as { gateway?: unknown } | null;
  return body !== null && typeof body === "object" && body.gateway === "ok" ? "signed-in" : "unknown";
}

/** Start watching this page's session. A page that never calls this is never told its session expired. */
export function startSessionWatch(watchDeps: SessionWatchDeps): void {
  deps = watchDeps;
}

export function isSessionExpired(): boolean {
  return isExpired;
}

/** The shell's socket opened: the gateway admitted its upgrade. */
export function noteShellSocketOpened(): void {
  noteSessionWorks();
}

/** The shell's socket closed, or an attempt to open it failed. */
export function noteShellSocketClosed(): void {
  failedSocketAttempts += 1;
  if (failedSocketAttempts >= SOCKET_FAILURES_BEFORE_PROBE) void checkSession();
}

/** One of the shell's own requests was answered with `status`. */
export function noteShellResponse(status: number): void {
  if (status === HTTP_UNAUTHORIZED) void checkSession();
  else if (status >= HTTP_OK && status < 300) noteSessionWorks();
}

function noteSessionWorks(): void {
  failedSocketAttempts = 0;
  workingSigns += 1;
  probeGapMs = PROBE_BASE_GAP_MS;
  nextProbeAt = 0;
  if (!isExpired) return;
  isExpired = false;
  deps?.onChange();
}

async function checkSession(): Promise<void> {
  const watch = deps;
  if (watch === null || isExpired || isProbing) return;
  const now = watch.now();
  if (now < nextProbeAt) return;
  nextProbeAt = now + probeGapMs;
  probeGapMs = Math.min(probeGapMs * 2, PROBE_MAX_GAP_MS);
  const signsBefore = workingSigns;
  isProbing = true;
  const state = await watch.probe().catch((e: unknown): GatewaySessionState => {
    console.warn("[si-session] the probe failed", e);
    return "unknown";
  });
  isProbing = false;
  if (state !== "signed-out" || signsBefore !== workingSigns || deps !== watch) return;
  isExpired = true;
  watch.onChange();
}

/** Forget everything, so the next test starts unwatched. Test-only. */
export function resetSessionWatchForTesting(): void {
  deps = null;
  isExpired = false;
  failedSocketAttempts = 0;
  isProbing = false;
  probeGapMs = PROBE_BASE_GAP_MS;
  nextProbeAt = 0;
  workingSigns = 0;
}
