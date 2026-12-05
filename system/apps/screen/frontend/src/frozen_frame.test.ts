// @vitest-environment jsdom
/** The copy of a dropped picture's last frame: shown only once a frame was copied, and taken away on the first frame
 *  the video renders again. */
import { describe, expect, it } from "vitest";

import { FrozenFrame } from "./frozen_frame";
import type { FramePainter } from "./frozen_frame";

function build(isFramePainted: boolean) {
  const video = document.createElement("video");
  const painted: HTMLCanvasElement[] = [];
  const painter: FramePainter = {
    paint(_video, canvas) {
      painted.push(canvas);
      return isFramePainted;
    },
  };
  return { video, painted, frozen: new FrozenFrame(video, painter) };
}

describe("FrozenFrame", () => {
  it("shows the copy only once a frame was copied", () => {
    const { frozen, painted } = build(false);
    frozen.show();
    expect(frozen.element.hidden).toBe(true);
    frozen.capture();
    expect(painted).toEqual([frozen.element]);
    frozen.show();
    expect(frozen.element.hidden).toBe(true);
    const withFrame = build(true);
    withFrame.frozen.capture();
    withFrame.frozen.show();
    expect(withFrame.frozen.element.hidden).toBe(false);
  });

  it("copies again only once the video has rendered a frame since the last copy", () => {
    const { frozen, video, painted } = build(true);
    frozen.capture();
    frozen.capture();
    expect(painted.length).toBe(1);
    video.dispatchEvent(new Event("timeupdate"));
    frozen.capture();
    expect(painted.length).toBe(2);
    frozen.capture();
    expect(painted.length).toBe(2);
  });

  it("counts the video's frames through its frame callback where it has one", () => {
    const video = document.createElement("video");
    const frameCallbacks: VideoFrameRequestCallback[] = [];
    video.requestVideoFrameCallback = (callback) => {
      frameCallbacks.push(callback);
      return frameCallbacks.length;
    };
    const painted: HTMLCanvasElement[] = [];
    const frozen = new FrozenFrame(video, {
      paint(_video, canvas) {
        painted.push(canvas);
        return true;
      },
    });
    frozen.capture();
    frozen.capture();
    expect(painted.length).toBe(1);
    const frame = {
      expectedDisplayTime: 0,
      height: 0,
      mediaTime: 0,
      presentationTime: 0,
      presentedFrames: 1,
      width: 0,
    };
    frameCallbacks[0](0, frame);
    frozen.capture();
    expect(painted.length).toBe(2);
    // The watcher asks for the next frame each time, so a later frame counts too.
    expect(frameCallbacks.length).toBe(2);
  });

  it("hides on the first frame the video renders, through its frame callback where it has one", () => {
    const { frozen, video } = build(true);
    const frameCallbacks: VideoFrameRequestCallback[] = [];
    video.requestVideoFrameCallback = (callback) => {
      frameCallbacks.push(callback);
      return frameCallbacks.length;
    };
    frozen.capture();
    frozen.show();
    frozen.hideOnNextFrame();
    expect(frozen.element.hidden).toBe(false);
    expect(frameCallbacks.length).toBe(1);
    frameCallbacks[0](0, {
      expectedDisplayTime: 0,
      height: 0,
      mediaTime: 0,
      presentationTime: 0,
      presentedFrames: 1,
      width: 0,
    });
    expect(frozen.element.hidden).toBe(true);
  });

  it("hides on the video's playing event where there is no frame callback", () => {
    const { frozen, video } = build(true);
    frozen.capture();
    frozen.show();
    frozen.hideOnNextFrame();
    expect(frozen.element.hidden).toBe(false);
    video.dispatchEvent(new Event("playing"));
    expect(frozen.element.hidden).toBe(true);
  });

  it("arms nothing while no copy is shown, and hides at once when told", () => {
    const { frozen, video } = build(true);
    frozen.hideOnNextFrame();
    frozen.capture();
    frozen.show();
    video.dispatchEvent(new Event("playing"));
    expect(frozen.element.hidden).toBe(false);
    frozen.hide();
    expect(frozen.element.hidden).toBe(true);
  });
});
