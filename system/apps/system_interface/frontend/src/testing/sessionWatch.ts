/**
 * The session watch's test double (``model/sessionExpiry.ts``): a watch whose probe answers what a test says, on a
 * clock only the test moves, with every ask and every change recorded.
 */

import { vi } from "vitest";
import { startSessionWatch } from "../model/sessionExpiry";
import type { GatewaySessionState } from "../model/sessionExpiry";

export interface FakeSessionWatch {
  readonly probe: ReturnType<typeof vi.fn<() => Promise<GatewaySessionState>>>;
  readonly onChange: ReturnType<typeof vi.fn<() => void>>;
  /** Move the watch's clock on. */
  advance(ms: number): void;
  /** Keep the probe's asks waiting until the returned function answers them. */
  holdProbe(): (state: GatewaySessionState) => void;
}

/** Watch the session with a probe that answers ``state`` (changed with ``probe.mockResolvedValue``), running
 *  ``redraw`` on every change. */
export function watchSession(state: GatewaySessionState, redraw: () => void = () => undefined): FakeSessionWatch {
  let now = 0;
  const probe = vi.fn<() => Promise<GatewaySessionState>>().mockResolvedValue(state);
  const onChange = vi.fn<() => void>(redraw);
  startSessionWatch({ probe, now: () => now, onChange });
  return {
    probe,
    onChange,
    advance: (ms) => {
      now += ms;
    },
    holdProbe: () => {
      let answer: (state: GatewaySessionState) => void = () => undefined;
      probe.mockReturnValue(
        new Promise<GatewaySessionState>((resolve) => {
          answer = resolve;
        }),
      );
      return answer;
    },
  };
}
