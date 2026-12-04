/**
 * The page's speech models: one managed load per engine, held in a TanStack query cache, so every surface of the
 * page asks for a model in one place and draws the load's state from one place. The worker that holds the model
 * (``workerHost.ts``) is the authority: what it tells the page's port is mirrored into the cache, so a page
 * learns a model came ready whichever page asked for it. The workspace's pages stay in step by each hearing the
 * one worker; all they say to one another is that a model was asked for, and of which engine, so a page on that
 * engine that is not yet connected connects.
 *
 * A load is a query a surface observes without fetching (a ``QueryObserver`` given ``enabled: false``) and asks
 * for with ``request``; its progress sits under a key of its own. Nothing here cancels a load or knows of any
 * interface: a surface that stops caring stops listening.
 *
 * Where the engine runs is its transport (``engineTransport.ts``): the page's own worker, or an engine an
 * embedding app hosts, chosen once per engine. The app's engine is used for as long as it works. When it refuses
 * the page, is lost, or fails while loading, the page runs the engine in its own worker for the rest of its life,
 * and the load that was running goes on there. A page on the app's engine connects only when the model is asked
 * for or the app, asked afresh, says it is loaded, since connecting is what starts the app's engine.
 */

import { QueryClient } from "@tanstack/query-core";
import { describeError } from "./download";
import { probeEngineDownload } from "./downloadProbe";
import { chooseEngineTransport, pageWorkerTransport } from "./engineTransport";
import type { EngineLoadProbe, EngineTransport } from "./engineTransport";
import { engineSpec } from "./engines";
import type { EngineId } from "./engines";
import type { TranscriptionResult } from "./speechEngine";
import type { StudioVoiceAccess } from "./studioVoice";
import type { PageDictationOptions } from "./support";
import type { EngineWorkerClient, PortFactory } from "./workerClient";
import {
  EngineWorkerLostError,
  connectEngineWorker,
  isEngineWorkerShared,
  openEngineWorkerPort,
} from "./workerClient";

/** A loaded speech model. */
export interface SpeechModel {
  readonly engineId: EngineId;
}

/** How far a model's download has got. */
export interface SpeechModelProgress {
  readonly loadedBytes: number;
  readonly totalBytes: number;
}

export function createVoiceQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // A model kept on the device loads with the network down, and a download that cannot start should fail
        // as itself rather than wait, paused, for a connection.
        networkMode: "always",
        // A load runs when a surface asks for it and at no other time: a failure is told as it is, and neither
        // the window being looked at again nor the network coming back asks again.
        retry: false,
        refetchOnWindowFocus: false,
        refetchOnReconnect: false,
        // A loaded model stays loaded until the worker says otherwise.
        staleTime: Infinity,
        gcTime: Infinity,
      },
    },
  });
}

let voiceQueryClient: QueryClient | null = null;

/** The page's one query client, made on first use. A test makes its own with ``createVoiceQueryClient``, so no
 *  case reads another's models. */
export function getVoiceQueryClient(): QueryClient {
  voiceQueryClient ??= createVoiceQueryClient();
  return voiceQueryClient;
}

/** What every page of the workspace hears a model being asked for on. */
export interface SpeechModelChannel {
  postMessage(message: unknown): void;
  onmessage: ((event: MessageEvent) => void) | null;
  close(): void;
}

export interface SpeechModelsDeps {
  queryClient: QueryClient;
  /** The transport an engine starts on (``engineTransport.ts``): given at once, or promised while an embedding
   *  app is asked whether it offers an engine of its own. */
  chooseTransport(engineId: EngineId): EngineTransport | Promise<EngineTransport>;
  /** The page's own worker. */
  pageWorker: EngineTransport;
  /** Whether an embedding app has said it offers its speech service, which a page can learn late; null where the
   *  page's app handed in no way to one. */
  studio: Pick<StudioVoiceAccess, "isOffered" | "onOffered"> | null;
  connect(engineId: EngineId, assetBase: string, openPort: PortFactory): EngineWorkerClient;
  /** What every page of the workspace hears a model being asked for on; null where the realm has none. */
  createChannel(): SpeechModelChannel | null;
  /** Have ``letGo`` called when the page is going away. */
  whenPageGoes(letGo: () => void): void;
}

export const SPEECH_MODEL_CHANNEL_NAME = "workspace-voice:speech-model";

let studioVoiceAccess: StudioVoiceAccess | null = null;

/** Hand the page's speech models the way to an embedding app's speech service (``studioVoice.ts``), or none: the
 *  page's app does this before the models are first made (``getSpeechModels``), which read it then. A page whose
 *  app hands in none runs every engine in its own worker. */
export function offerStudioVoice(access: StudioVoiceAccess | null): void {
  studioVoiceAccess = access;
}

/** The page's speech models as a page runs them, over what its app handed in with ``offerStudioVoice``. */
export function defaultSpeechModelsDeps(): SpeechModelsDeps {
  const pageWorker = pageWorkerTransport({
    isShared: isEngineWorkerShared(),
    probeDownload: (options) => probeEngineDownload(options),
    openPort: openEngineWorkerPort,
  });
  const studio = studioVoiceAccess;
  return {
    queryClient: getVoiceQueryClient(),
    chooseTransport: (engineId) =>
      chooseEngineTransport(engineId, {
        studio,
        pageWorker,
        engineIdentity: (id) => {
          const { repo, commit } = engineSpec(id);
          return { id, repo, commit };
        },
      }),
    pageWorker,
    studio,
    connect: connectEngineWorker,
    createChannel: () =>
      typeof BroadcastChannel === "function" ? new BroadcastChannel(SPEECH_MODEL_CHANNEL_NAME) : null,
    // ``pagehide`` is what a frame's own window is told as its iframe is taken out of its parent's document, which
    // is how the chat's root lets a chat page go, and what any page is told as it is left.
    whenPageGoes: (letGo) => {
      if (typeof addEventListener === "function") addEventListener("pagehide", letGo);
    },
  };
}

export interface SpeechModels {
  /** The engine's managed load as TanStack query options (key and queryFn). Observe it with a ``QueryObserver``
   *  given ``enabled: false``; ask for the load with ``request``. ``status: "success"`` means the model is
   *  loaded; ``fetchStatus: "fetching"`` means a load this page asked for is in flight. */
  loadQueryOptions(options: PageDictationOptions): {
    queryKey: readonly unknown[];
    queryFn: () => Promise<SpeechModel>;
  };
  /** Where the progress of the load the worker is running is kept, whichever page asked: null between loads,
   *  and nothing before the first load the page hears of. */
  progressQueryKey(options: PageDictationOptions): readonly unknown[];
  /** Ask for the model: one load per engine however many ask, and a load already in flight is joined rather
   *  than restarted. Settles with the model, or rejects with why it could not be loaded. Nothing cancels a
   *  load: a caller that stops caring just stops listening. */
  request(options: PageDictationOptions): Promise<SpeechModel>;
  /** What a load of the model would cost, asked afresh of wherever the engine runs: whether it would download,
   *  how much, and whether it needs telling of at all; null when that cannot be told just now. Loads nothing
   *  and connects to nothing. */
  probe(options: PageDictationOptions): Promise<EngineLoadProbe | null>;
  /** Where the probe's answer is kept afresh once it has changed under the page: when the engine moves to the
   *  page's own worker, that worker's answer, or null while it is being asked; and when the app's late word that it
   *  offers its service moves the engine from the page's own worker to the app's, the app's answer. Nothing is
   *  kept for an engine that still runs where it was first chosen to. */
  fallBackProbeQueryKey(options: PageDictationOptions): readonly unknown[];
  /** Find out, without loading anything, what the engine the pages share already holds; resolves once the page
   *  knows. ``isDownloaded`` is the probe's answer. */
  discover(options: PageDictationOptions, isDownloaded: boolean): Promise<void>;
  /** The page's port to the engine, which dictation transcribes on; connected on first use, and connected again
   *  after a loss. On an engine an app hosts, which can be let go under the page, a job waits for the model to be
   *  loaded again. */
  engine(options: PageDictationOptions): EngineWorkerClient;
}

function loadQueryKey(options: PageDictationOptions): readonly unknown[] {
  return ["speech-model", options.engineId];
}

function progressQueryKey(options: PageDictationOptions): readonly unknown[] {
  return ["speech-model-progress", options.engineId];
}

function fallBackProbeQueryKey(options: PageDictationOptions): readonly unknown[] {
  return ["speech-model-fall-back-probe", options.engineId];
}

const PAGE_WORKER_KIND: EngineTransport["kind"] = "page-worker";

// A connection lost under a job is made again, since what holds the engine may only have been restarted. Lost under
// the next job too, it is failing at the work itself, and trying it for ever would keep a dictation from its words.
// One lost while nothing was asked of it costs nobody anything, and is not counted.
const JOBS_LOST_BEFORE_FALLING_BACK = 2;

interface EngineConnection {
  readonly client: EngineWorkerClient;
  /** Where the connection goes. */
  readonly transport: EngineTransport;
  /** Settles once the worker has said what it holds, or is lost before it could. */
  readonly greeted: Promise<void>;
  /** Have the cache say nothing of what the engine holds, as when the connection is lost. */
  forget(): void;
}

export function createSpeechModels(deps: SpeechModelsDeps): SpeechModels {
  const { queryClient } = deps;
  const connections = new Map<EngineId, EngineConnection>();
  // The transport each engine is on, chosen at the first need of it: a promise while it is being chosen.
  const transports = new Map<EngineId, EngineTransport | Promise<EngineTransport>>();
  // The engines on the page's own worker only because the app had not said it offers its service. The choice is
  // the page's to remake when the app says so, until a load on the page's own worker begins: a person asks for the
  // model there, or the page finds that worker's engine already loaded.
  const provisional = new Set<EngineId>();
  // The options each engine was last probed with, to probe it again by when its transport changes.
  const probed = new Map<EngineId, PageDictationOptions>();
  // The engines this page wants to know about, each with the options to connect by.
  const watched = new Map<EngineId, PageDictationOptions>();
  // The engines this page has reached through something other than its own worker, which can let an engine go, or
  // go away itself, under a page that is using it.
  const lent = new Set<EngineId>();
  // How many of an engine's jobs, one after another, such a connection was lost under.
  const jobsLostInARow = new Map<EngineId, number>();
  // How many jobs such an engine has in hand: waiting for the model, or with the engine.
  const jobsInHand = new Map<EngineId, number>();
  // The connections the page itself let go of as it went. What was pending on one fails as lost, which says
  // nothing against the engine it went to.
  const letGoByPage = new WeakSet<EngineConnection>();
  let channel: SpeechModelChannel | null = null;

  const transportOf = (engineId: EngineId): EngineTransport | Promise<EngineTransport> => {
    const held = transports.get(engineId);
    if (held !== undefined) return held;
    const chosen = deps.chooseTransport(engineId);
    if (!(chosen instanceof Promise)) {
      transports.set(engineId, chosen);
      if (chosen === deps.pageWorker && deps.studio !== null && !deps.studio.isOffered()) provisional.add(engineId);
      return chosen;
    }
    const choosing: Promise<EngineTransport> = chosen.then(
      (transport) => {
        // Something that could not wait may have settled the engine on the page's own worker meanwhile.
        if (transports.get(engineId) === choosing) transports.set(engineId, transport);
        return settledTransport(engineId);
      },
      () => settledTransport(engineId),
    );
    transports.set(engineId, choosing);
    return choosing;
  };

  /** The engine's transport now. One still being chosen is settled as the page's own worker, for something that
   *  cannot wait on the choice. */
  const settledTransport = (engineId: EngineId): EngineTransport => {
    const held = transportOf(engineId);
    if (!(held instanceof Promise)) return held;
    transports.set(engineId, deps.pageWorker);
    return deps.pageWorker;
  };

  /** Run ``run`` with the engine's transport: at once when it is chosen, and otherwise when it has been. What
   *  ``run`` throws is the promise's failure either way. */
  const withTransport = <T>(engineId: EngineId, run: (transport: EngineTransport) => T | Promise<T>): Promise<T> => {
    const held = transportOf(engineId);
    if (held instanceof Promise) return held.then(run);
    try {
      return Promise.resolve(run(held));
    } catch (error) {
      return Promise.reject(error);
    }
  };

  /** Keep the cache saying what the engine's worker says on ``client``; answers the way to have it say nothing. */
  const mirror = (client: EngineWorkerClient, options: PageDictationOptions): (() => void) => {
    const loadKey = loadQueryKey(options);
    const progressKey = progressQueryKey(options);
    const setProgress = (progress: SpeechModelProgress | null): void => {
      queryClient.setQueryData<SpeechModelProgress | null>(progressKey, progress);
    };
    const setLoaded = (engineId: EngineId): void => {
      queryClient.setQueryData<SpeechModel>(loadKey, { engineId });
      setProgress(null);
      // An engine that has the model loaded with no job waiting on it is working again, and a job lost before is
      // forgotten. A model loaded for a waiting job is that job being tried again, which has shown nothing yet.
      if ((jobsInHand.get(options.engineId) ?? 0) === 0) jobsLostInARow.delete(options.engineId);
    };
    const setNotLoaded = (): void => {
      // A load this page asked for is left to settle as itself: a reset would cancel it, and its request would
      // reject as cancelled rather than with the model or with why there is none.
      void queryClient.resetQueries({ queryKey: loadKey, exact: true, fetchStatus: "idle" });
      setProgress(null);
    };
    client.onMessage((message) => {
      switch (message.type) {
        case "hello":
          if (message.loaded !== null) setLoaded(message.loaded.engineId);
          break;
        case "ready":
          setLoaded(message.engineId);
          break;
        case "progress":
          setProgress({ loadedBytes: message.loadedBytes, totalBytes: message.totalBytes });
          break;
        case "load-error":
          setProgress(null);
          break;
        case "unloaded":
          setNotLoaded();
          break;
      }
    });
    client.onLost(setNotLoaded);
    return setNotLoaded;
  };

  const greeting = (client: EngineWorkerClient): Promise<void> =>
    new Promise((resolve) => {
      client.onMessage((message) => {
        if (message.type === "hello") resolve();
      });
      client.onLost(resolve);
    });

  const connection = (options: PageDictationOptions): EngineConnection => {
    const held = connections.get(options.engineId);
    // One the page let go of as it went stands, dead, until the page is asked something again (``comeBack``):
    // whatever is tried again on a page's way out fails on it, and opens nothing a going page would leave behind.
    if (held !== undefined && (!held.client.isDead || letGoByPage.has(held))) return held;
    const transport = settledTransport(options.engineId);
    const client = deps.connect(options.engineId, options.assetBase, transport.openPort);
    if (transport === deps.pageWorker) {
      // An engine found loaded on the page's own worker is a load begun there.
      client.onMessage((message) => {
        if ((message.type === "hello" && message.loaded !== null) || message.type === "ready") {
          provisional.delete(options.engineId);
        }
      });
    }
    const forget = mirror(client, options);
    const made: EngineConnection = { client, transport, greeted: greeting(client), forget };
    connections.set(options.engineId, made);
    if (transport !== deps.pageWorker) lent.add(options.engineId);
    return made;
  };

  /** Run the engine in the page's own worker from here on: the transport ``failed`` went by is not tried again
   *  for as long as the page lives. What a load costs is the page's worker's to say from now, and a surface that
   *  drew from the probe hears so. */
  const fallBack = (failed: EngineConnection, options: PageDictationOptions): void => {
    transports.set(options.engineId, deps.pageWorker);
    failed.client.dispose();
    const key = fallBackProbeQueryKey(options);
    queryClient.setQueryData<EngineLoadProbe | null>(key, null);
    deps.pageWorker.probe(options).then(
      (probe) => {
        if (probe === null) return;
        // The page's worker may have downloaded and loaded the model while its store was being asked.
        const isLoaded = queryClient.getQueryData(loadQueryKey(options)) !== undefined;
        const answer: EngineLoadProbe = { ...probe, isDownloaded: probe.isDownloaded || isLoaded };
        queryClient.setQueryData<EngineLoadProbe | null>(key, answer);
      },
      (error: unknown) =>
        console.warn(`Could not tell what the speech model costs to load in the page: ${describeError(error)}`),
    );
  };

  /** Load the engine where it runs now. A transport other than the page's own worker that refuses the page, is
   *  lost, or cannot load is fallen back from, and the same load goes on in the page's worker, so whoever asked
   *  sees a load and not a failure of something they never chose. */
  const load = (options: PageDictationOptions): Promise<SpeechModel> => {
    const made = connection(options);
    if (made.transport === deps.pageWorker) provisional.delete(options.engineId);
    return made.client
      .load(() => undefined)
      .then(
        () => ({ engineId: options.engineId }),
        (error: unknown) => {
          if (made.transport === deps.pageWorker || letGoByPage.has(made)) throw error;
          fallBack(made, options);
          return load(options);
        },
      );
  };

  /** The page's channel, opened on first use and heard from then on; null where the realm has none. */
  const openChannel = (): SpeechModelChannel | null => {
    if (channel !== null) return channel;
    channel = deps.createChannel();
    if (channel === null) return null;
    channel.onmessage = (event: MessageEvent) => {
      const data: unknown = event.data;
      if (typeof data !== "object" || data === null) return;
      const { type, engineId, transport: kind } = data as { type?: unknown; engineId?: unknown; transport?: unknown };
      if (type !== "speech-model-requested" || typeof engineId !== "string") return;
      const askedOf = kind === undefined ? PAGE_WORKER_KIND : kind;
      const options = watched.get(engineId);
      if (options === undefined) return;
      // The engine this page is on is about to load a model another page asked for: connected, this page hears it
      // happen. A model asked for of any other engine is nothing this page could hear, and connecting for it
      // would start an engine nobody has asked.
      void withTransport(engineId, (transport) => {
        if (transport.kind === askedOf) connection(options);
      });
    };
    return channel;
  };

  /** Tell the workspace's other pages the model is being asked for of ``transport``, where pages share it. Asked
   *  of the page's own worker it is said as it always was, which a page of an earlier build hears too; asked of
   *  any other engine it names which. */
  const announce = (options: PageDictationOptions, transport: EngineTransport): void => {
    if (!transport.isShared) return;
    openChannel()?.postMessage({
      type: "speech-model-requested",
      engineId: options.engineId,
      ...(transport.kind === PAGE_WORKER_KIND ? {} : { transport: transport.kind }),
    });
  };

  const loadQueryOptions = (options: PageDictationOptions) => ({
    queryKey: loadQueryKey(options),
    // The download's progress reaches the cache as the worker tells it (``mirror``), whichever page asked.
    queryFn: (): Promise<SpeechModel> => withTransport(options.engineId, () => load(options)),
  });

  /** Transcribe on an engine that may have been let go since the dictation began: the model is asked for
   *  first when the page no longer has it loaded, so the job waits for a load rather than failing for the want
   *  of one, wherever the engine runs by then. */
  const transcribeLoaded = async (
    options: PageDictationOptions,
    audio: Float32Array,
  ): Promise<TranscriptionResult> => {
    if (queryClient.getQueryData(loadQueryKey(options)) === undefined) {
      await queryClient.query(loadQueryOptions(options));
    }
    const made = connection(options);
    try {
      const result = await made.client.transcribe(audio);
      jobsLostInARow.delete(options.engineId);
      return result;
    } catch (error) {
      const isLostByEngine = error instanceof EngineWorkerLostError && !letGoByPage.has(made);
      if (isLostByEngine && made.transport !== deps.pageWorker) {
        const lost = (jobsLostInARow.get(options.engineId) ?? 0) + 1;
        jobsLostInARow.set(options.engineId, lost);
        if (lost >= JOBS_LOST_BEFORE_FALLING_BACK) fallBack(made, options);
      }
      throw error;
    }
  };

  /** Find out, on ``transport``, what the engine the pages share already holds (``discover``). */
  const discoverOn = (
    transport: EngineTransport,
    options: PageDictationOptions,
    isDownloaded: boolean,
  ): Promise<void> | undefined => {
    // A worker of the page's own starts empty.
    if (!transport.isShared) return;
    watched.set(options.engineId, options);
    openChannel();
    const { askIsLoaded } = transport;
    if (askIsLoaded === null) {
      // Only the worker can say what it holds. Nothing can be loaded there that was never downloaded, and a
      // page whose user has not set dictation up should not start the worker.
      if (isDownloaded) return connection(options).greeted;
      return;
    }
    // An engine that says whether it is loaded is asked each time, since it loads and lets go with no word to
    // a page that is not connected, and is taken at its word: connecting to one that is not loaded would
    // start it for a page nobody has dictated on.
    return askIsLoaded().then((isLoaded) => {
      // A page that has fallen back meanwhile has a load in its own worker to tell it what that holds.
      if (isLoaded && settledTransport(options.engineId) === transport) return connection(options).greeted;
    });
  };

  /** The app has said, late, that it offers its service: an engine whose choice was provisional is chosen again.
   *  Its own worker's connection, which holds no load, is let go. Should the app take the engine, what a load
   *  costs is the app's to say from now, which a surface that drew from the probe hears, and what the app's engine
   *  already holds is found out as a composer mounting would. */
  const takeLateOffer = (engineId: EngineId): void => {
    if (!provisional.delete(engineId)) return;
    transports.delete(engineId);
    const held = connections.get(engineId);
    if (held !== undefined && held.transport === deps.pageWorker) {
      connections.delete(engineId);
      held.client.dispose();
    }
    withTransport(engineId, async (transport) => {
      if (transport === deps.pageWorker) return;
      const options = probed.get(engineId) ?? watched.get(engineId);
      if (options === undefined) return;
      const cost = await transport.probe(options);
      if (cost !== null && settledTransport(engineId) === transport) {
        queryClient.setQueryData<EngineLoadProbe | null>(fallBackProbeQueryKey(options), cost);
      }
      const watchedOptions = watched.get(engineId);
      if (watchedOptions !== undefined) await discoverOn(transport, watchedOptions, cost?.isDownloaded ?? false);
    }).catch((error: unknown) =>
      console.warn(`Could not move the speech model to the app's speech service: ${describeError(error)}`),
    );
  };

  deps.studio?.onOffered(() => {
    for (const engineId of [...provisional]) takeLateOffer(engineId);
  });

  const engine = (options: PageDictationOptions): EngineWorkerClient => {
    const { client } = connection(options);
    // The page's own worker keeps its engine for as long as it lives, and its jobs go straight to it.
    if (!lent.has(options.engineId)) return client;
    return {
      engineId: client.engineId,
      get isDead() {
        return client.isDead;
      },
      load: (onProgress) => client.load(onProgress),
      transcribe: async (audio) => {
        jobsInHand.set(options.engineId, (jobsInHand.get(options.engineId) ?? 0) + 1);
        try {
          return await transcribeLoaded(options, audio);
        } finally {
          jobsInHand.set(options.engineId, (jobsInHand.get(options.engineId) ?? 1) - 1);
        }
      },
      onUnloaded: (listener) => client.onUnloaded(listener),
      onMessage: (listener) => client.onMessage(listener),
      onLost: (listener) => client.onLost(listener),
      dispose: () => client.dispose(),
    };
  };

  // A connection to the page's own worker dies with the page. One to an engine an app hosts is held by the app,
  // which the page outlives only as far as the relays above it notice it gone, so the page lets go of each as it
  // goes. A page that comes back knows nothing of what such an engine holds, and connects anew.
  deps.whenPageGoes(() => {
    for (const made of connections.values()) {
      if (made.transport === deps.pageWorker || made.client.isDead) continue;
      letGoByPage.add(made);
      made.client.dispose();
      made.forget();
    }
  });

  /** The page is being asked something, which only a page that is there can be: a connection it let go of when it
   *  went no longer stands in the way of a new one. */
  const comeBack = (engineId: EngineId): void => {
    const held = connections.get(engineId);
    if (held !== undefined && letGoByPage.has(held)) connections.delete(engineId);
  };

  /** What a load costs where the engine runs (``probe``). An engine can move while one transport is being asked:
   *  to the app's on its late yes, or back to the page's own worker. The answer of the transport it left would
   *  draw a surface from the wrong engine, so the one it is on by then is asked instead. */
  const probe = (options: PageDictationOptions): Promise<EngineLoadProbe | null> =>
    withTransport(options.engineId, async (transport) => {
      probed.set(options.engineId, options);
      const cost = await transport.probe(options);
      // Read as it stands, a choice still being made included: settling one here would end the app's late offer.
      return transportOf(options.engineId) === transport ? cost : probe(options);
    });

  return {
    loadQueryOptions,
    progressQueryKey,
    request(options) {
      comeBack(options.engineId);
      // The other pages are told once it is known which engine is asked, and the load does not wait on that: it is
      // in flight from the ask, so a surface shows it from the press that asked, whatever is still being learnt.
      withTransport(options.engineId, (transport) => announce(options, transport)).catch((error: unknown) =>
        console.warn(`The workspace's other pages could not be told of the speech model: ${describeError(error)}`),
      );
      return queryClient.query(loadQueryOptions(options));
    },
    probe,
    fallBackProbeQueryKey,
    discover(options, isDownloaded) {
      comeBack(options.engineId);
      return withTransport(options.engineId, (transport) => discoverOn(transport, options, isDownloaded));
    },
    engine,
  };
}

let speechModels: SpeechModels | null = null;

/** The page's speech models, over the page's query client; made on first use. */
export function getSpeechModels(): SpeechModels {
  speechModels ??= createSpeechModels(defaultSpeechModelsDeps());
  return speechModels;
}
