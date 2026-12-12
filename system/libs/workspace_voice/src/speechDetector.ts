/**
 * The speech detector (the workspace-voice-input spec, D3): Silero VAD v5 with Sculptor's tuning, scoring every
 * 32 ms frame the microphone's worklet posts and marking where utterances start and end. The page keeps the
 * microphone, the audio context, vad-web's worklet and its frame logic; the model itself runs in the engine worker
 * on the speech model's runtime (``sileroModel.ts``), so dictation starts one WebAssembly runtime, not two.
 * Releasing the detector lets the microphone and the context go, so the system's microphone light goes out the
 * moment dictation stops.
 */

import { FrameProcessor } from "@ricky0123/vad-web/dist/frame-processor";
import type { FrameProcessorEvent } from "@ricky0123/vad-web/dist/frame-processor";
import { Message } from "@ricky0123/vad-web/dist/messages";
import type { DetectorConnection } from "./workerClient";

/** Local-Vocal's endpointing, as Sculptor ships it: speech at probability 0.5, the end counted below 0.35, 800 ms
 *  of such frames ends the utterance, and a segment under 200 ms is a misfire. */
export const SPEECH_DETECTOR_TUNING = {
  positiveSpeechThreshold: 0.5,
  negativeSpeechThreshold: 0.35,
  redemptionMs: 800,
  preSpeechPadMs: 300,
  minSpeechMs: 200,
} as const;

/** One frame of the detector: 512 samples, 32 ms at 16 kHz. */
export const FRAME_SAMPLES = 512;
export const FRAME_MS = 32;

export const WORKLET_PATH = "vad/vad.worklet.bundle.min.js";
const WORKLET_PROCESSOR = "vad-helper-worklet";

/** Where the detector's model runs: the page's port to the engine worker. */
export interface DetectorScorer {
  openDetector(): Promise<DetectorConnection>;
}

export interface SpeechDetectorOptions {
  /** Where the page serves the detector's worklet: ``vad/`` under it. */
  assetBase: string;
  scorer: DetectorScorer;
  getStream(): Promise<MediaStream>;
  /** Every frame, speech or not, with the detector's probability that it is speech. The frame's buffer is the
   *  detector's own; copy it to keep it. */
  onFrame(frame: Float32Array, speechProbability: number): void;
  onSpeechStart(): void;
  onSpeechEnd(): void;
  /** Speech started but ended before ``minSpeechMs``: there was nothing to hear. */
  onMisfire(): void;
  /** A frame could not be scored (the engine worker was lost, or the model failed): called once, and the detector
   *  scores nothing after it. */
  onFailure(error: unknown): void;
}

export interface SpeechDetector {
  /** Open the microphone and start scoring; rejects with the microphone's own error when it cannot be opened. */
  start(): Promise<void>;
  /** Release the microphone and the audio context; the detector is spent. */
  release(): Promise<void>;
}

export interface SpeechDetectorDeps {
  createAudioContext(): AudioContext;
  /** Feed ``stream`` through the worklet at ``workletUrl``, handing each 16 kHz frame it posts to ``onFrame``;
   *  answers the function that disconnects it. */
  connectWorklet(
    context: AudioContext,
    stream: MediaStream,
    workletUrl: string,
    onFrame: (frame: Float32Array) => void,
  ): Promise<() => void>;
}

async function connectVadWorklet(
  context: AudioContext,
  stream: MediaStream,
  workletUrl: string,
  onFrame: (frame: Float32Array) => void,
): Promise<() => void> {
  await context.audioWorklet.addModule(workletUrl);
  const node = new AudioWorkletNode(context, WORKLET_PROCESSOR, {
    processorOptions: { frameSamples: FRAME_SAMPLES },
  });
  node.port.onmessage = (event: MessageEvent<{ message?: string; data?: unknown }>) => {
    if (event.data.message === Message.AudioFrame && event.data.data instanceof ArrayBuffer) {
      onFrame(new Float32Array(event.data.data));
    }
  };
  const source = new MediaStreamAudioSourceNode(context, { mediaStream: stream });
  source.connect(node);
  return () => {
    source.disconnect();
    node.port.postMessage(Message.SpeechStop);
    node.port.onmessage = null;
  };
}

export function defaultSpeechDetectorDeps(): SpeechDetectorDeps {
  return { createAudioContext: () => new AudioContext(), connectWorklet: connectVadWorklet };
}

/** Load the detector's model in the engine worker; the microphone is opened by ``start``. */
export async function createSpeechDetector(
  options: SpeechDetectorOptions,
  deps: SpeechDetectorDeps = defaultSpeechDetectorDeps(),
): Promise<SpeechDetector> {
  const connection = await options.scorer.openDetector();
  let audioContext: AudioContext;
  try {
    audioContext = deps.createAudioContext();
  } catch (error) {
    connection.close();
    throw error;
  }
  let stream: MediaStream | null = null;
  let disconnect: (() => void) | null = null;
  let isReleased = false;
  let hasFailed = false;
  // Frames are scored one at a time, in the order the worklet posts them.
  let queue: Promise<void> = Promise.resolve();

  const handleEvent = (event: FrameProcessorEvent): void => {
    if (isReleased) return;
    switch (event.msg) {
      case Message.FrameProcessed:
        options.onFrame(event.frame, event.probs.isSpeech);
        break;
      case Message.SpeechStart:
        options.onSpeechStart();
        break;
      case Message.SpeechEnd:
        options.onSpeechEnd();
        break;
      case Message.VADMisfire:
        options.onMisfire();
        break;
    }
  };

  const processor = new FrameProcessor(
    async (frame) => {
      const isSpeech = await connection.score(frame);
      return { isSpeech, notSpeech: 1 - isSpeech };
    },
    () => connection.reset(),
    { ...SPEECH_DETECTOR_TUNING, submitUserSpeechOnPause: false },
    FRAME_MS,
  );

  const handleFrame = (frame: Float32Array): void => {
    queue = queue
      .then(() => (isReleased || hasFailed ? undefined : processor.process(frame, handleEvent)))
      .catch((error: unknown) => {
        if (isReleased || hasFailed) return;
        hasFailed = true;
        options.onFailure(error);
      });
  };

  return {
    async start() {
      stream = await options.getStream();
      if (isReleased) {
        for (const track of stream.getTracks()) track.stop();
        return;
      }
      const connected = await deps.connectWorklet(
        audioContext,
        stream,
        `${options.assetBase}${WORKLET_PATH}`,
        handleFrame,
      );
      if (isReleased) {
        connected();
        return;
      }
      disconnect = connected;
      processor.resume();
      // A click's activation can expire during a long start, leaving the context suspended under the autoplay
      // policy, and a suspended detector hears nothing.
      if (audioContext.state === "suspended") await audioContext.resume();
    },
    async release() {
      if (isReleased) return;
      isReleased = true;
      disconnect?.();
      if (stream !== null) for (const track of stream.getTracks()) track.stop();
      await audioContext.close().catch(() => undefined);
      // Last: in the chat root the connection is a framed page's, which may be gone.
      connection.close();
    },
  };
}
