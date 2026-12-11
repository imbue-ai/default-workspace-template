import type { DetectorModel } from "../sileroModel";

/** The loader of a host whose test opens no voice detector. */
export async function noDetectorModel(): Promise<DetectorModel> {
  throw new Error("This test opens no voice detector");
}

/** A detector model that scores each frame by its first sample, its state counting the frames it has seen, so a
 *  test can tell detectors apart and see a reset. */
export function fakeDetectorModel(): DetectorModel<{ frames: number }> & { states: { frames: number }[] } {
  const states: { frames: number }[] = [];
  return {
    states,
    newState() {
      const state = { frames: 0 };
      states.push(state);
      return state;
    },
    async score(state, frame) {
      state.frames += 1;
      return frame[0];
    },
  };
}
