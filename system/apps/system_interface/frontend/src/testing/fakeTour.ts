/**
 * The show-around tour's test doubles: a fake of its two routes (``GET`` and ``POST /api/tour``), whose record is set
 * by hand, whose read and writes can be made to fail, and whose every write is recorded; and a short list of cards,
 * one of each kind the tour draws but a card about the avatar's window, which the tests that need one add to it.
 */

import type { TourApi, TourRecord } from "../model/tour";
import type { TourCard } from "../model/tourCards";

/** What a card holds when it carries nothing beyond its words. */
const PLAIN_CARD = {
  bullets: null,
  target: null,
  chromeAnchor: null,
  image: null,
  links: [],
  buttonLabel: null,
  width: null,
  hasLogoStrip: false,
  hasPhoneQr: false,
} as const;

/** Three cards: one the avatar says, one about a chrome control with a link, one at the launcher with a picture,
 *  bullets, and the Done label. */
export const FAKE_TOUR_CARDS: readonly TourCard[] = [
  { ...PLAIN_CARD, id: "a", text: "Hello there.", target: "avatar" },
  {
    ...PLAIN_CARD,
    id: "b",
    text: "About sharing.",
    chromeAnchor: "share",
    links: [{ label: "Join us", url: "https://example.com/discord", service: "discord", hasQr: false }],
  },
  {
    ...PLAIN_CARD,
    id: "c",
    text: "Devices.",
    bullets: ["Laptops", "Phones"],
    target: "launcher",
    image: { url: "https://cdn.example/devices.png", alt: "devices", aspect: 2 },
    buttonLabel: "Done",
  },
];

export class FakeTourApi implements TourApi {
  record: TourRecord;
  isFetchFailing = false;
  /** When set, a read answers only once ``resolveFetch`` is called, with the record as it was when the read began. */
  isFetchDeferred = false;
  /** When set, a write settles only once ``resolveWrites`` is called. */
  isWriteDeferred = false;
  /** While set, a write is refused: it is listed as asked for, and the record keeps what it held. */
  isWriteFailing = false;
  readonly writes: TourRecord[] = [];
  private deferredFetch: (() => void) | null = null;
  private deferredWrites: (() => void)[] = [];

  constructor(
    options: {
      isSeen?: boolean;
      resumeCardId?: string | null;
      isFinished?: boolean;
      isChecklistOffered?: boolean;
    } = {},
  ) {
    this.record = {
      isSeen: options.isSeen ?? false,
      resumeCardId: options.resumeCardId ?? null,
      isFinished: options.isFinished ?? false,
      isChecklistOffered: options.isChecklistOffered ?? false,
    };
  }

  async fetch(): Promise<TourRecord> {
    if (this.isFetchFailing) throw new Error("down");
    const snapshot = this.record;
    if (!this.isFetchDeferred) return snapshot;
    return new Promise((resolve) => {
      this.deferredFetch = () => resolve(snapshot);
    });
  }

  resolveFetch(): void {
    this.deferredFetch?.();
    this.deferredFetch = null;
  }

  async write(record: TourRecord): Promise<void> {
    this.writes.push(record);
    if (this.isWriteFailing) throw new Error("down");
    this.record = record;
    if (!this.isWriteDeferred) return;
    await new Promise<void>((resolve) => this.deferredWrites.push(resolve));
  }

  resolveWrites(): void {
    for (const resolve of this.deferredWrites.splice(0)) resolve();
  }
}
