/** The last frame of a picture that dropped, kept in view while a fresh peer is set up (docs/system/specs/screen/spec.md
 *  section 5.4). A video element whose track ended goes black in some browsers, and a new stream is black until its
 *  first keyframe arrives, so the frame is copied to a canvas drawn over the video (when the page goes hidden, and
 *  when a peer is given up or reported dropped), shown while the stream is reconnecting, and dropped on the first
 *  frame the new stream renders. The canvas is laid out and anchored as the video is, so the copy sits exactly where
 *  the picture was. */

/** Copies the video's current frame onto the canvas; false when the video has no frame to copy. */
export interface FramePainter {
  paint(video: HTMLVideoElement, canvas: HTMLCanvasElement): boolean;
}

export const canvasPainter: FramePainter = {
  paint(video, canvas) {
    if (video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA || video.videoWidth === 0 || video.videoHeight === 0)
      return false;
    const context = canvas.getContext("2d");
    if (context === null) return false;
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    context.drawImage(video, 0, 0);
    return true;
  },
};

export class FrozenFrame {
  readonly element = document.createElement("canvas");
  private hasFrame = false;
  private isShown = false;
  /** Whether the video has rendered a frame since the last copy. A video that stopped rendering (a transport the
   *  phone suspended, a track that ended) still reports a frame but paints black, and a copy of it would replace
   *  the good one taken while frames flowed. */
  private isFrameFreshSinceCapture = false;

  constructor(
    private readonly video: HTMLVideoElement,
    private readonly painter: FramePainter = canvasPainter,
  ) {
    this.element.className = "screen-frozen-frame absolute inset-0 size-full bg-inverse-surface object-contain";
    this.element.dataset.screenFrozenFrame = "true";
    this.element.hidden = true;
    this.watchFrames();
  }

  /** Note every frame the video renders, through its frame callback where the browser has one, else through the
   *  time updates a playing stream reports a few times a second. */
  private watchFrames(): void {
    if (typeof this.video.requestVideoFrameCallback === "function") {
      const onFrame = () => {
        this.isFrameFreshSinceCapture = true;
        this.video.requestVideoFrameCallback(onFrame);
      };
      this.video.requestVideoFrameCallback(onFrame);
      return;
    }
    this.video.addEventListener("timeupdate", () => {
      this.isFrameFreshSinceCapture = true;
    });
  }

  /** Copy the video's frame now, if it has one and has rendered one since the last copy: the copy stands for the
   *  picture until it is next copied. */
  capture(): void {
    if (this.hasFrame && !this.isFrameFreshSinceCapture) return;
    if (!this.painter.paint(this.video, this.element)) return;
    this.hasFrame = true;
    this.isFrameFreshSinceCapture = false;
  }

  /** Draw the copy over the video, when there is one. */
  show(): void {
    if (!this.hasFrame) return;
    this.isShown = true;
    this.element.hidden = false;
  }

  hide(): void {
    this.isShown = false;
    this.element.hidden = true;
  }

  /** Take the copy away once the video renders a frame of its own (the first the fresh stream paints), so there is
   *  no black between the two; nothing happens when no copy is shown. */
  hideOnNextFrame(): void {
    if (!this.isShown) return;
    // Not every browser has the frame callback (jsdom and older Safari among them); the playing event is the fallback.
    if (typeof this.video.requestVideoFrameCallback === "function") {
      this.video.requestVideoFrameCallback(() => this.hide());
      return;
    }
    this.video.addEventListener("playing", () => this.hide(), { once: true });
  }
}
