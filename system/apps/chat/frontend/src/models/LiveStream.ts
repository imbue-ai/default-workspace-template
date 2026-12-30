/**
 * An event stream that knows when it has died.
 *
 * The browser reports a stream's end as an error, but not always: a phone that changes networks can leave one that
 * never opens, or that carries nothing more, with no word to the page. The chat app never leaves a stream silent for
 * long (``_stream_filtered_events``), so one that says nothing is lost too.
 */

import { SilenceDeadline } from "./silenceDeadline";

/** How long a stream has to open. The server's first bytes follow its registering the stream. */
export const STREAM_OPEN_DEADLINE_MS = 10_000;
/** How long an open stream may say nothing: two of the server's keepalives (``_SSE_KEEPALIVE_SECONDS``), and slack. */
export const STREAM_SILENCE_DEADLINE_MS = 20_000;

/** The server's named event for a stream with nothing else to say (``_SSE_KEEPALIVE_FRAME``). */
const KEEPALIVE_EVENT = "keepalive";

export interface LiveStreamHandlers {
  readonly onOpen: () => void;
  readonly onMessage: (data: string) => void;
  /** The stream ended or went silent, and is closed. Called once, and never after ``close``. */
  readonly onLost: () => void;
}

export class LiveStream {
  private readonly source: EventSource;
  private readonly silence: SilenceDeadline;
  private readonly onKeepalive = (): void => this.noteHeard();
  private isOpened = false;

  constructor(url: string, handlers: LiveStreamHandlers) {
    this.source = new EventSource(url);
    const lose = (): void => {
      this.close();
      handlers.onLost();
    };
    this.silence = new SilenceDeadline(lose);
    this.silence.expectWithin(STREAM_OPEN_DEADLINE_MS);
    this.source.onopen = () => {
      this.isOpened = true;
      this.noteHeard();
      handlers.onOpen();
    };
    this.source.onmessage = (event: MessageEvent) => {
      this.noteHeard();
      handlers.onMessage(event.data as string);
    };
    this.source.addEventListener(KEEPALIVE_EVENT, this.onKeepalive);
    this.source.onerror = lose;
  }

  /** Whether the server has registered the stream: from then on it carries every new event. */
  get isOpen(): boolean {
    return this.isOpened;
  }

  /** Give the stream up now if its silence is overdue, as after the page slept. */
  checkSilence(): void {
    this.silence.checkNow();
  }

  close(): void {
    this.isOpened = false;
    this.silence.clear();
    this.source.onopen = null;
    this.source.onmessage = null;
    this.source.onerror = null;
    this.source.removeEventListener(KEEPALIVE_EVENT, this.onKeepalive);
    this.source.close();
  }

  private noteHeard(): void {
    this.silence.expectWithin(STREAM_SILENCE_DEADLINE_MS);
  }
}
