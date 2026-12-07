/** The media path: neko's offer arrives over its socket (``signal/provide``), the answer and candidates go back
 *  the same way, the H.264 track lands in the ``<video>`` (docs/system/specs/screen/spec.md section 5.3). Server
 *  candidates are rewritten to the endpoints ``connect-info`` named; the peer connection carries its ICE servers
 *  and ``iceTransportPolicy: "all"``, so a direct pair wins by priority whenever one connects. The ``IcePolicy``
 *  escalates a connection that does not come up: relay servers and an ICE restart, then the screencast. A picture
 *  that was shown and then dropped is ``reconnecting``, its last frame kept in view, until a peer connects again;
 *  a sign-in frame shown again after its phone put it away asks for a fresh peer at once (``resume``). */

import { candidatesToAdd } from "./candidates";
import { CONNECT_DEADLINE_MS, IcePolicy, SCREENCAST_RETRY_DELAYS_MS } from "./ice_policy";
import type { NekoSocket } from "./neko_socket";
import { pageStorage, readNeedsRelay, rememberNeedsRelay } from "./relay_memory";
import { windowScheduler } from "./scheduler";
import { fetchConnectInfo } from "./service_client";
import type { ConnectInfo } from "./state";
import { EMPTY_CONNECT_INFO } from "./state";

export type StreamStatus = "idle" | "connecting" | "reconnecting" | "connected" | "failed" | "screencast";

/** A ``connect-info`` answer asked for ahead of the first request (the viewer asks at page load, ``startup.ts``). */
export interface PrefetchedConnectInfo {
  /** Whether it was asked for with the relay servers. */
  readonly isRelay: boolean;
  readonly answer: Promise<ConnectInfo>;
  /** ``performance.now()`` when it was asked for. */
  readonly askedAt: number;
}

// How long after the server closed its peer a new one is asked for, and after a failed connect-info fetch another
// is tried.
const REREQUEST_MS = 1500;
// How old a prefetched connect-info may be for the first request to use it rather than ask again: a relay
// credential in it expires, and a first request that late followed a slow start.
const PREFETCH_MAX_AGE_MS = 30_000;
// How many fresh peers a resumed stream asks for on a drop before the usual escalation takes over again: one for
// the peer the phone's sleep killed, one for a try that fails on a network still waking.
const RESUME_FRESH_REQUESTS = 2;

/** Whether a rejected ``play()`` is the autoplay policy's refusal to play with sound. A play stays pending until
 *  frames arrive, and a ``srcObject`` reset meanwhile (a release, the fall to the screencast, a close) rejects it
 *  with an AbortError, which is the stream's own doing and no refusal. */
function isPlayRefusal(error: unknown): boolean {
  return typeof error === "object" && error !== null && (error as { name?: unknown }).name === "NotAllowedError";
}

export interface NekoStreamOptions {
  /** The video element refused to play (a browser that wants a gesture before sound). */
  readonly onPlayRefused?: () => void;
  /** How long the screencast waits before each WebRTC retry (``ice_policy.ts``); the default is the workspace's. */
  readonly screencastRetryDelaysMs?: readonly number[];
  /** A peer whose picture was shown is about to be given up, or was reported dropped, while the video element may
   *  still hold its last frame (``frozen_frame.ts`` copies it). */
  readonly onPictureDropping?: () => void;
}

export class NekoStream {
  private pc: RTCPeerConnection | null = null;
  private pending: RTCIceCandidateInit[] = [];
  private retryTimer = 0;
  private videoId = "watch";
  private isAudioEnabled = false;
  private isReleased = false;
  private connectInfo: ConnectInfo = EMPTY_CONNECT_INFO;
  private isRelayAttempt = false;
  /** Counts requests, so the answer to a connect-info fetch a later request superseded asks for nothing. */
  private requestGeneration = 0;
  private status: StreamStatus = "idle";
  private primed: PrefetchedConnectInfo | null = null;
  /** How many drops a resume still answers with a fresh peer; zero outside a resume. */
  private resumeFreshRequestsLeft = 0;
  private resumeDeadlineMs = CONNECT_DEADLINE_MS;
  readonly policy: IcePolicy;
  private readonly onStatus: (status: StreamStatus) => void;
  private readonly onPlayRefused: () => void;
  private readonly onPictureDropping: () => void;

  constructor(
    private readonly socket: NekoSocket,
    private readonly video: HTMLVideoElement,
    onStatusChanged: (status: StreamStatus) => void,
    /** The data channel neko opens on every peer (the cursor comes over it, ``remote_cursor.ts``). */
    private readonly onDataChannel: (channel: RTCDataChannel) => void = () => undefined,
    options: NekoStreamOptions = {},
  ) {
    this.onStatus = (status) => {
      this.status = status;
      onStatusChanged(status);
    };
    this.onPlayRefused = options.onPlayRefused ?? (() => undefined);
    this.onPictureDropping = options.onPictureDropping ?? (() => undefined);
    this.policy = new IcePolicy(
      {
        fetchRelayInfo: () => fetchConnectInfo(true),
        restartIce: (info) => this.restartIce(info),
        fallbackToScreencast: () => this.fallbackToScreencast(),
        retryFromScreencast: (info) => this.restartIce(info),
        rememberRelay: () => rememberNeedsRelay(pageStorage()),
      },
      windowScheduler,
      CONNECT_DEADLINE_MS,
      options.screencastRetryDelaysMs ?? SCREENCAST_RETRY_DELAYS_MS,
    );
    socket.on("signal/provide", (payload) => {
      this.onProvide(payload).catch((error) => console.error("[screen] webrtc setup failed", error));
    });
    const renegotiate = (payload: Record<string, unknown>) => {
      this.onOffer(String(payload.sdp ?? "")).catch((error) => console.error("[screen] renegotiation failed", error));
    };
    socket.on("signal/offer", renegotiate);
    socket.on("signal/restart", renegotiate);
    socket.on("signal/answer", (payload) => {
      this.pc
        ?.setRemoteDescription({ type: "answer", sdp: String(payload.sdp ?? "") })
        .catch((error) => console.warn("[screen] neko's answer was not accepted", error));
    });
    socket.on("signal/candidate", (payload) => {
      const candidate = payload as unknown as RTCIceCandidateInit;
      if (this.pc?.remoteDescription) this.addCandidate(candidate);
      else this.pending.push(candidate);
    });
    socket.on("signal/close", () => {
      // neko echoes a close the viewer asked for; an unasked one means the server dropped its peer, and a fresh
      // one is asked for with the same endpoints, no escalation.
      if (this.pc === null || this.isReleased) return;
      this.notePictureDropping();
      this.pc.close();
      this.pc = null;
      this.showConnecting();
      window.clearTimeout(this.retryTimer);
      this.retryTimer = window.setTimeout(() => this.request(this.videoId), REREQUEST_MS);
    });
  }

  /** Ask for a peer: ``connect-info`` first (with the relay servers up front on a network that needed them last
   *  time, spec section 5.3), then neko's offer for the announced video profile, with audio as ``setAudioEnabled``
   *  last said (off until unmuted in a workspace, on from the start in a sign-in frame; spec section 8.3). The
   *  answer to a fetch that a later request or a release superseded asks for nothing, and
   *  a failed fetch is tried again after a moment, so a stream asked for once keeps asking until it is released. */
  request(videoId: string): void {
    this.videoId = videoId;
    this.isReleased = false;
    window.clearTimeout(this.retryTimer);
    const generation = ++this.requestGeneration;
    const isRelay = readNeedsRelay(pageStorage());
    // Decided now, not when connect-info answers: a fresh peer spends the resume's budget as it is asked for.
    const deadlineMs = this.isResuming ? this.resumeDeadlineMs : undefined;
    this.showConnecting();
    (this.takePrimed(isRelay) ?? fetchConnectInfo(isRelay))
      .then((connectInfo) => {
        if (generation !== this.requestGeneration || this.isReleased) return;
        this.connectInfo = connectInfo;
        this.isRelayAttempt = isRelay;
        this.pending = [];
        this.socket.send("signal/request", {
          video: { selector: { id: videoId, type: "exact" } },
          audio: { disabled: !this.isAudioEnabled },
        });
        this.policy.attemptStarted(isRelay, deadlineMs);
      })
      .catch((error) => {
        if (generation !== this.requestGeneration || this.isReleased) return;
        console.error("[screen] connect-info failed", error);
        this.retryTimer = window.setTimeout(() => this.request(videoId), REREQUEST_MS);
      });
  }

  /** Hand the next request a ``connect-info`` answer already asked for; it is used once, by that request, when it
   *  was asked with the relay servers exactly when the request would ask with them and is still fresh. */
  primeConnectInfo(prefetched: PrefetchedConnectInfo): void {
    this.primed = prefetched;
  }

  private takePrimed(isRelay: boolean): Promise<ConnectInfo> | null {
    const primed = this.primed;
    this.primed = null;
    if (primed === null || primed.isRelay !== isRelay) return null;
    return performance.now() - primed.askedAt <= PREFETCH_MAX_AGE_MS ? primed.answer : null;
  }

  /** Whether a peer is up or being set up. */
  get hasPeer(): boolean {
    return this.pc !== null;
  }

  private get isResuming(): boolean {
    return this.resumeFreshRequestsLeft > 0;
  }

  /** The page is shown again (a sign-in frame, after its phone put it away and suspended the transport): until a
   *  peer connects, a drop the browser reports is answered with a fresh peer at once, with ``deadlineMs`` to
   *  connect, rather than left to the escalation that a lost connection otherwise goes through, and a peer that is
   *  not connected now is replaced the same way. One that is connected is left alone, since the browser may yet
   *  find it dead and report so. */
  resume(deadlineMs: number): void {
    if (this.status === "idle" || this.isReleased) return;
    this.resumeFreshRequestsLeft = RESUME_FRESH_REQUESTS;
    this.resumeDeadlineMs = deadlineMs;
    if (this.status !== "connected") this.requestFreshPeer();
  }

  /** The peer in hand is given up and another asked for, with the endpoints already held, the resume's deadline
   *  and no escalation; the request comes before the budget is spent, so the last fresh peer is a resume attempt
   *  too. */
  private requestFreshPeer(): void {
    this.notePictureDropping();
    this.pc?.close();
    this.pc = null;
    this.policy.reset();
    this.request(this.videoId);
    this.resumeFreshRequestsLeft -= 1;
  }

  /** What ``connect-info`` last told this stream, and whether the attempt in flight carries relay servers. */
  get lastConnectInfo(): ConnectInfo {
    return this.connectInfo;
  }

  get isRelay(): boolean {
    return this.isRelayAttempt;
  }

  /** The peer's statistics, or null without a peer. */
  getStats(): Promise<RTCStatsReport> | null {
    return this.pc === null ? null : this.pc.getStats();
  }

  /** The user asked for another WebRTC try from the screencast. */
  retryNow(): void {
    this.policy.retryNow();
  }

  selectVideo(videoId: string): void {
    this.videoId = videoId;
    if (this.pc) this.socket.send("signal/video", { selector: { id: videoId, type: "exact" } });
  }

  /** Audio for this session alone: neko unpauses the track for an enabled session (spec section 8.3). */
  setAudioEnabled(isEnabled: boolean): void {
    this.isAudioEnabled = isEnabled;
    this.video.muted = !isEnabled;
    if (this.pc) this.socket.send("signal/audio", { disabled: !isEnabled });
  }

  /** Close the media on purpose (the viewer is hidden, spec section 8.2): neko drops this peer and, with the last
   *  one, the encoder; the socket and the session stay. */
  release(): void {
    this.isReleased = true;
    this.resumeFreshRequestsLeft = 0;
    window.clearTimeout(this.retryTimer);
    this.policy.reset();
    if (this.pc) {
      this.socket.send("signal/close");
      this.pc.close();
      this.pc = null;
    }
    this.video.srcObject = null;
    this.onStatus("idle");
  }

  close(): void {
    window.clearTimeout(this.retryTimer);
    this.isReleased = true;
    this.resumeFreshRequestsLeft = 0;
    this.policy.reset();
    this.pc?.close();
    this.pc = null;
    this.video.srcObject = null;
    this.onStatus("idle");
  }

  private configuration(): RTCConfiguration {
    return { iceServers: this.connectInfo.ice_servers, iceTransportPolicy: "all" };
  }

  /** The picture that was shown is about to go: its last frame is the viewer's to keep. */
  private notePictureDropping(): void {
    if (this.status === "connected" || this.status === "reconnecting") this.onPictureDropping();
  }

  /** A peer is being set up or set up again. While the screencast shows the Screen (a retry from it, a re-request
   *  after the server dropped a retry's peer, a late peer that failed) it keeps showing until a peer connects, so
   *  the status stays; the policy alone decides what is tried next. A picture that was shown is kept in view, its
   *  last frame standing, and the status says it is coming back rather than that nothing has connected yet. */
  private showConnecting(): void {
    if (this.status === "screencast") return;
    const isPictureShown = this.status === "connected" || this.status === "reconnecting";
    this.onStatus(isPictureShown ? "reconnecting" : "connecting");
  }

  /** Relay servers arrived: give them to the live peer and have neko restart ICE (``signal/restart`` answers with
   *  an ICE-restart offer); a peer that cannot take them, or none, gets a fresh offer instead. */
  private restartIce(info: ConnectInfo | null): void {
    if (info !== null) this.connectInfo = info;
    this.isRelayAttempt = true;
    this.pending = [];
    if (this.pc !== null && this.pc.connectionState !== "closed") {
      try {
        this.pc.setConfiguration(this.configuration());
        this.socket.send("signal/restart");
        this.showConnecting();
        return;
      } catch (error) {
        console.warn("[screen] the peer could not take new ICE servers; asking for a fresh one", error);
      }
    }
    this.pc?.close();
    this.pc = null;
    this.showConnecting();
    this.socket.send("signal/request", {
      video: { selector: { id: this.videoId, type: "exact" } },
      audio: { disabled: !this.isAudioEnabled },
    });
  }

  private fallbackToScreencast(): void {
    this.pc?.close();
    this.pc = null;
    this.video.srcObject = null;
    this.onStatus("screencast");
  }

  private addCandidate(candidate: RTCIceCandidateInit): void {
    for (const rewritten of candidatesToAdd(candidate, this.connectInfo)) {
      this.pc
        ?.addIceCandidate(rewritten)
        .catch((error) => console.warn("[screen] a server candidate was not accepted", rewritten.candidate, error));
    }
  }

  private async onProvide(payload: Record<string, unknown>): Promise<void> {
    window.clearTimeout(this.retryTimer);
    this.pc?.close();
    const pc = new RTCPeerConnection(this.configuration());
    this.pc = pc;
    pc.onicecandidate = (event) => {
      if (event.candidate) this.socket.send("signal/candidate", event.candidate.toJSON());
    };
    pc.ontrack = (event) => {
      if (event.track.kind !== "video") return;
      if ("jitterBufferTarget" in event.receiver)
        (event.receiver as { jitterBufferTarget: number }).jitterBufferTarget = 0;
      this.video.srcObject = event.streams[0];
      // A browser that will not play with sound before a gesture refuses here; the viewer decides what to do.
      this.video.play().catch((error: unknown) => {
        if (isPlayRefusal(error)) this.onPlayRefused();
      });
    };
    pc.onconnectionstatechange = () => {
      if (this.pc === pc) this.onPeerState(pc.connectionState);
    };
    pc.ondatachannel = (event) => this.onDataChannel(event.channel);
    await this.onOffer(String(payload.sdp ?? ""));
  }

  private async onOffer(sdp: string): Promise<void> {
    const pc = this.pc;
    if (!pc || !sdp) return;
    await pc.setRemoteDescription({ type: "offer", sdp });
    for (const candidate of this.pending.splice(0)) this.addCandidate(candidate);
    await pc.setLocalDescription(await pc.createAnswer());
    this.socket.send("signal/answer", { sdp: pc.localDescription?.sdp ?? "" });
  }

  private onPeerState(state: RTCPeerConnectionState): void {
    if (state === "connected") {
      this.resumeFreshRequestsLeft = 0;
      this.policy.connected();
      this.onStatus("connected");
    } else if (state === "disconnected") {
      // A drop after a resume is the suspended transport, not a path gone bad: a fresh peer, not a wait for the
      // browser to call it failed. Elsewhere ICE may yet bring the pair back, so the picture waits for it.
      if (this.isResuming) this.requestFreshPeer();
      else {
        this.notePictureDropping();
        this.showConnecting();
      }
    } else if (state === "failed") {
      if (this.isResuming) {
        this.requestFreshPeer();
        return;
      }
      this.notePictureDropping();
      this.showConnecting();
      this.policy.failed();
    }
  }
}
