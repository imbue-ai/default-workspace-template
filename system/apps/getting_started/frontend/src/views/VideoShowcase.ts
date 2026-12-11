/**
 * The reels at the top of the Showcase page (``SHOWCASE_REELS``): people talking about what they built, one at a
 * time in a carousel on the brand's pale green. Each slide is the reel on the left and, on the right, its title,
 * its category tags, what they do with it, and "Add to my workspace", which adds the app it shows, as the
 * pop-over's button does, when it is one the page presents.
 *
 * Each reel plays by itself as its slide comes up (muted, since a browser only lets a page start a video without a
 * click when it is silent; the person can turn the sound on, and it stays on for the next reel) and the carousel
 * moves to the next slide when it ends, wrapping round. A slide whose reel is not uploaded yet shows a quiet
 * placeholder and moves on after a few seconds instead, unless the pointer is over the carousel or focus is in it.
 * Someone who asked for less motion gets no autoplay: they press play, and the carousel still moves on when the
 * reel ends. Arrows on either side, dots under the panel and a sideways swipe move between slides too; with one
 * reel there is nothing to move between, so they are left out. In a narrow window the panel stacks, the reel
 * centred above its text, and the arrows give way to the dots and the swipe.
 */

import m from "mithril";
import { icon } from "@imbue/workspace-ui/src/components/icons";
import type { ShowcaseApp, ShowcaseReel } from "./showcaseApps";
import { isPublished, mediaUrl, reelTags } from "./showcaseApps";
import { ADD_TO_WORKSPACE_LABEL } from "./TemplatePopover";
import { tagChips } from "./TemplateShowcase";

/** The slide one step from ``index`` in ``direction``, wrapping at both ends. */
export function stepSlide(index: number, direction: -1 | 1, count: number): number {
  return count === 0 ? 0 : (index + direction + count) % count;
}

/** What the reel's placeholder says until the file is uploaded. */
export const REEL_PLACEHOLDER_LABEL = "Video coming soon";

const ARROW_GLYPH_SIZE = 20;
/** How long a slide whose reel is missing stays before the carousel moves on, in milliseconds. */
export const AUTO_ADVANCE_MS = 7000;
// How often the carousel checks whether a slide's time is up.
const AUTO_ADVANCE_TICK_MS = 250;
// How far a touch must travel sideways, in pixels, to count as a swipe to the next or previous slide.
const SWIPE_DISTANCE = 40;
const PLAY_GLYPH =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="28" height="28" fill="currentColor" ' +
  'aria-hidden="true"><path d="M8 5.5v13l11-6.5z"/></svg>';

export interface VideoShowcaseAttrs {
  reels: readonly ShowcaseReel[];
  /** The Featured apps, to find the one a slide's button opens. */
  apps: readonly ShowcaseApp[];
  /** Add the slide's app to this workspace, as the Featured pop-over's "Add to my workspace" does. */
  onAdd: (app: ShowcaseApp) => void;
}

/** The Featured app a reel's button opens, or null when it names none or one Showcase does not present. */
export function reelApp(reel: ShowcaseReel, apps: readonly ShowcaseApp[]): ShowcaseApp | null {
  return reel.appSlug === "" ? null : (apps.find((app) => app.slug === reel.appSlug) ?? null);
}

/** Whether the person asked their system for less motion, in which case the carousel never flips by itself. */
function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function VideoShowcase(): m.Component<VideoShowcaseAttrs> {
  let index = 0;
  // A slide moves on when its reel ends; a slide with no playable reel moves on after AUTO_ADVANCE_MS instead,
  // held while the pointer is over the carousel, focus is in it, or the page is hidden.
  let elapsedMs = 0;
  let isHovered = false;
  let isFocused = false;
  let timer: ReturnType<typeof setInterval> | null = null;
  let slideCount = 0;
  let currentReelSrc = "";
  // Reels start muted, so the browser lets them play by themselves; the person's choice carries to the next reel.
  let isMuted = true;

  function show(next: number): void {
    index = next;
    elapsedMs = 0;
  }

  function next(): void {
    if (slideCount < 2) return;
    show(stepSlide(index, 1, slideCount));
  }

  function tick(): void {
    if (slideCount < 2 || !brokenReels.has(currentReelSrc)) return;
    if (isHovered || isFocused || document.hidden) return;
    elapsedMs += AUTO_ADVANCE_TICK_MS;
    if (elapsedMs < AUTO_ADVANCE_MS) return;
    next();
    m.redraw();
  }
  // Where a touch on the panel began, so a sideways swipe can move between slides on a phone.
  let touchStartX: number | null = null;
  // The reels that failed to load (not uploaded yet), so their slides show the placeholder.
  const brokenReels = new Set<string>();

  function arrow(direction: -1 | 1, count: number): m.Vnode {
    const isNext = direction === 1;
    return m(
      "button",
      {
        type: "button",
        class:
          `getting-started-video-arrow absolute top-1/2 ${isNext ? "right-4" : "left-4"} z-floating flex size-12 ` +
          "-translate-y-1/2 cursor-pointer items-center justify-center rounded-full text-content-inverse " +
          "shadow-raised transition-colors duration-base focus-ring-gap max-md:hidden",
        "aria-label": isNext ? "Next video" : "Previous video",
        "data-video-step": isNext ? "next" : "previous",
        onclick: () => {
          show(stepSlide(index, direction, count));
        },
      },
      m.trust(icon(isNext ? "chevron-right" : "chevron-left", { size: ARROW_GLYPH_SIZE })),
    );
  }

  function reelFrame(reel: ShowcaseReel): m.Vnode {
    const src = mediaUrl(reel.video);
    return m(
      "div",
      {
        class:
          "getting-started-video-frame relative aspect-9/16 w-full max-w-[220px] shrink-0 overflow-hidden rounded-xl " +
          "bg-surface-inverse shadow-overlay",
      },
      brokenReels.has(src)
        ? m(
            "div",
            {
              class: "flex h-full w-full flex-col items-center justify-center gap-3 text-content-inverse-subtle",
              "data-video-placeholder": "",
            },
            [
              m(
                "span",
                {
                  class: "flex size-14 items-center justify-center rounded-full border border-content-inverse-subtle",
                },
                m.trust(PLAY_GLYPH),
              ),
              m("span", { class: "getting-started-meta" }, REEL_PLACEHOLDER_LABEL),
            ],
          )
        : m("video", {
            key: reel.slug,
            class: "h-full w-full object-cover",
            src,
            poster: mediaUrl(reel.poster),
            controls: true,
            playsinline: true,
            autoplay: !prefersReducedMotion(),
            muted: isMuted,
            preload: "auto",
            "aria-label": reel.title,
            oncreate: (created: m.VnodeDOM) => {
              // Muted has to be set on the element itself for a browser to let it start without a click.
              const video = created.dom as HTMLVideoElement;
              video.muted = isMuted;
              if (!prefersReducedMotion()) void video.play?.()?.catch(() => undefined);
            },
            onerror: () => {
              brokenReels.add(src);
              elapsedMs = 0;
            },
            onvolumechange: (event: Event) => {
              isMuted = (event.currentTarget as HTMLVideoElement).muted;
            },
            // When the reel ends, the carousel moves to the next one.
            onended: () => {
              next();
            },
          }),
    );
  }

  return {
    oncreate() {
      timer = setInterval(tick, AUTO_ADVANCE_TICK_MS);
    },
    onremove() {
      if (timer !== null) clearInterval(timer);
      timer = null;
    },
    view(vnode) {
      const { reels, apps, onAdd } = vnode.attrs;
      const slides = reels;
      slideCount = slides.length;
      if (slides.length === 0) return null;
      index = Math.min(index, slides.length - 1);
      const reel = slides[index];
      currentReelSrc = mediaUrl(reel.video);
      // The button adds the slide's app, so it shows only for one Featured presents and that is published.
      const linked = reelApp(reel, apps);
      const app = linked !== null && isPublished(linked) ? linked : null;
      const isCarousel = slides.length > 1;
      return m(
        "div",
        {
          class: "getting-started-videos",
          "data-videos": "",
          onmouseenter: () => {
            isHovered = true;
          },
          onmouseleave: () => {
            isHovered = false;
          },
          onfocusin: () => {
            isFocused = true;
          },
          onfocusout: (event: FocusEvent) => {
            const next = event.relatedTarget as Node | null;
            isFocused = next !== null && (event.currentTarget as HTMLElement).contains(next);
          },
        },
        [
          m(
            "div",
            {
              class:
                "getting-started-video-panel relative flex items-center gap-10 rounded-xl px-24 py-8 " +
                "max-md:flex-col max-md:gap-6 max-md:px-5 max-md:py-6",
              "data-video": reel.slug,
              // A sideways swipe moves between slides, which matters most where the arrows are hidden.
              ontouchstart: (event: TouchEvent) => {
                touchStartX = event.touches[0]?.clientX ?? null;
              },
              ontouchend: (event: TouchEvent) => {
                const endX = event.changedTouches[0]?.clientX;
                if (!isCarousel || touchStartX === null || endX === undefined) return;
                const travelled = endX - touchStartX;
                touchStartX = null;
                if (Math.abs(travelled) >= SWIPE_DISTANCE)
                  show(stepSlide(index, travelled < 0 ? 1 : -1, slides.length));
              },
            },
            [
              isCarousel ? arrow(-1, slides.length) : null,
              reelFrame(reel),
              m("div", { class: "min-w-0 flex-1 max-md:w-full" }, [
                m("h3", { class: "getting-started-featured-title m-0 text-content" }, reel.title),
                reelTags(reel, apps).length === 0 ? null : m("div", { class: "mt-3" }, tagChips(reelTags(reel, apps))),
                m("p", { class: "getting-started-body m-0 mt-4 max-w-xl text-content" }, reel.description),
                app === null
                  ? null
                  : m(
                      "button",
                      {
                        type: "button",
                        class:
                          "getting-started-video-cta getting-started-popover-primary mt-6 cursor-pointer rounded-md max-phone:w-full " +
                          "bg-surface-primary-bold px-8 py-4 text-content-on-primary transition-colors duration-base " +
                          "hover:bg-primary-hover focus-ring-gap",
                        onclick: () => onAdd(app),
                      },
                      ADD_TO_WORKSPACE_LABEL,
                    ),
              ]),
              isCarousel ? arrow(1, slides.length) : null,
            ],
          ),
          isCarousel
            ? m(
                "div",
                { class: "mt-3 flex justify-center" },
                slides.map((each, position) =>
                  m(
                    "button",
                    {
                      key: each.slug,
                      type: "button",
                      // The press area is larger than the dot, so it is easy to hit with a finger.
                      class:
                        "getting-started-video-dot group flex h-8 cursor-pointer items-center px-1.5 focus-ring-gap",
                      "aria-label": `Show ${each.person}'s video`,
                      "aria-current": position === index ? "true" : undefined,
                      onclick: () => {
                        show(position);
                      },
                    },
                    m("span", {
                      class:
                        "block h-2 rounded-full transition-[width,background-color] duration-slow " +
                        (position === index ? "w-6 bg-content" : "w-2 bg-border-strong group-hover:bg-content-subtle"),
                    }),
                  ),
                ),
              )
            : null,
        ],
      );
    },
  };
}
