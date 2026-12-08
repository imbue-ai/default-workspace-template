# workspace_voice

Dictation for the workspace's pages (the workspace-voice-input spec in the
mngr repository): speech recognized on the user's own device, in a worker the
page starts, or in an engine an app that embeds the page hosts and offers it
(see [Where the engine runs](#where-the-engine-runs)), so a workspace pays no
memory for voice. Source only, like
`workspace_ui`: there is no build here, each app's vite build compiles the
modules it imports (`@imbue/workspace-voice/src/<module>`), and the package is a
member of the npm workspace rooted at `system/package.json`. The chat's composer
is the one surface that uses it.

- `src/engines.ts` and `src/voice_models.json`: the engine registry. Every
  engine dictation can run, with the Hugging Face commit its files are taken
  at, each file's size and SHA-256, the precision of its weights (8-bit, the
  only weights dictation runs: every engine runs on WebAssembly, on every
  device), the most audio one call may carry, and its licence; and the engine
  each kind of device runs by default: Moonshine Base (66.9 MB) on a desktop,
  and Moonshine Tiny (32 MB), the lighter model and the smaller download, on a
  touch device (a phone or tablet, told by a finger being the primary
  pointer). A browser's override names any registered engine instead, for a
  side-by-side evaluation.
- `src/download.ts` and `src/fileStore.ts`: getting an engine's pinned files:
  from the store the last load kept them in when they check out, else straight
  from Hugging Face, each checked against its size and hash before the engine
  sees it and kept for next time. The store is the browser's own Cache Storage
  on the workspace's origin, one entry per pinned URL, pruned to the files the
  registry pins, evicted by the browser under storage pressure like any site's,
  and never trusted: every file read back is checked again.
- `src/workerProtocol.ts`, `src/workerHost.ts`, `src/workerClient.ts`,
  `src/engineWorker.ts`: the engine worker. One SharedWorker per workspace
  origin and engine (a dedicated worker where the browser has none), which
  every chat page connects to; it gets the files, loads the engine,
  transcribes one job at a time in arrival order, and keeps the engine loaded
  for as long as a page of the workspace is open. It tells each page
  what it already holds as the page connects, and every page each step of a
  load, whichever page asked for it.
- `src/downloadProbe.ts`: whether the speech model is already on this device,
  for a page that runs the engine in its own worker: the engine's pinned files,
  looked for in the page's own Cache Storage, with the size the download would
  be. Presence alone; the load checks every file again.
- `src/engineTransport.ts`, `src/studioVoice.ts`: where the engine protocol
  goes, and the one other place it can go than the page's own worker; see
  [Where the engine runs](#where-the-engine-runs).
- `src/speechModel.ts`: the page's speech models, one managed load per engine
  held in a TanStack Query cache (`@tanstack/query-core`). A surface observes
  an engine's load, asks for it (one load runs however many ask, and a load in
  flight is joined), reads the download's progress, asks what a load would cost
  (`probe`), finds out what the engine the workspace's pages share already
  holds, and gets the page's port to transcribe on, all from one place. The
  worker is the authority: what it tells the page's port is mirrored into the
  cache, so a page learns a model came ready whichever page asked, and a page
  that hears another ask for a model connects to hear the worker load it. It
  chooses each engine's transport, and falls back from one that fails.
- `src/transformersEngine.ts`: the transformers.js adapter the worker loads an
  engine with, its caches off; imported by the worker alone, since it carries
  the speech runtime.
- `src/speechDetector.ts`: Silero VAD v5 through vad-web, with Sculptor's
  tuning, scoring every 32 ms frame and marking utterances.
- `src/streamingTurn.ts`: one utterance's streaming state, ported from
  Sculptor's voice entry: a bounded window re-transcribed for the live tail,
  sliced at real pauses into heads committed once each, so dictation has no
  length limit and each preview costs the same.
- `src/scheduler.ts`: the one inference lane: commits in audio order ahead of
  the newest preview, a failed commit retried twice in place, and the words
  held for Retry or Discard when it keeps failing.
- `src/dictation.ts`: what a composer drives once the speech model is loaded:
  start, stop, cancel, and the events it draws from (the state, the input
  level, final words, the unfinished tail, and problems). A dictation loads
  nothing itself: the composer asks the page's speech models for the model
  first, and the dictation transcribes on the page's port to the engine
  worker, which it leaves open when it is disposed.
  `describeSpeechModelLoadError` puts a failed load in the words a composer
  shows, and `isSpeechModelLoadProblem` tells such a problem from the others. One dictation runs per workspace: a start anywhere stops the one
  running elsewhere.
- `src/readyChime.ts`: the two short bell tones a composer plays as dictation
  reaches listening, so a user who pressed the mic and looked away knows when
  to speak; woken from the press, since the browser lets a page sound only
  after a gesture.
- `src/liveSpan.ts`: where the words land in a box of text: at the caret, the
  unfinished tail rewritten in place, only final words saved, and words fitted
  to the sentence around them.
- `src/microphone.ts` and `src/support.ts`: the microphone's failures in the
  user's words, whether a page can offer dictation at all, and the shortcut as
  the platform spells it.
- `src/runtimeAssets.ts`: the vite plugin that ships the runtime's own
  WebAssembly, the detector's worklet, and the detector's model with an app's
  build under `assets/voice/`, so no code loads from a third-party host.

## Where the engine runs

A transport (`src/engineTransport.ts`) is where the engine protocol
(`src/workerProtocol.ts`) goes. It says whether the workspace's pages share the
engine, what a load would cost, whether the engine is loaded already, and how to
open a port. Everything above the port (the worker's client, the speech models,
the scheduler, a composer) is the same on either of the two:

| Transport | The engine | A load costs | Shared by |
|---|---|---|---|
| `page-worker` | The page's own worker, on WebAssembly | A download from Hugging Face unless the page's Cache Storage keeps the files | The workspace's pages, where the browser has SharedWorker |
| `studio` | An engine hosted by the app that embeds the page | What the app says: nothing, when it ships the files | Every page the app serves |

A page in a plain browser, or on a phone, has only the first, and behaves
exactly as it did before the second existed.

### The app's service

An embedding app (Imbue Studio's desktop app; the studio voice service design in
the mngr repository) offers its engine through the embed contract, version 21.
The page asks with four of its messages and hears four back, relayed by the
workspace's shell and the chat's root to the app and back. The page sends and
hears them through two functions its app hands in, the chat's `sendToEmbedder`
and `setEmbedderMessageHandler`, as a `StudioVoiceChannel` in
`src/studioVoice.ts`, and calls no `postMessage` for them itself.

```ts
interface StudioVoiceAccess {
  readonly channel: StudioVoiceChannel; // the contract's eight types, a send, and a handler per type
  isOffered(): boolean;
  onOffered(listener: () => void): void; // called when isOffered turns true
}
```

- The chat's page hands its speech models a `StudioVoiceAccess` with
  `offerStudioVoice` (`src/speechModel.ts`) before they are first made. A page
  whose app hands in none runs every engine in its own worker.
- `isOffered` is the app's word, through the shell's handshake, that it
  transcribes speech (`transcribesSpeech`), together with the page's own
  knowledge that the contract module it was built with knows the voice types. A
  page that is told no, in a plain browser, on a phone, under an older app, or
  built with an older contract module, sends nothing and runs its own worker.
- The app's word can come late: the chrome says what it can do only after the
  shell announces itself, so a page can be greeted with no and told yes a
  moment later. A no is provisional. Until a load begins on the page's own
  worker (a person asks for the model, or the page finds that worker's engine
  loaded), a yes (`onOffered`) makes the page choose again: it asks the app, and
  on an offer lets go of an idle connection to its own worker, keeps the app's
  answer of what a load costs under `fallBackProbeQueryKey`, where a composer
  that drew the mic already follows a changed cost, and connects where the app
  says its engine is loaded. A yes after a load has begun on the page's own
  worker changes nothing for that page.
- Every ask carries an id the page draws, 32 random hex characters: a
  describe's `callId` and a connection's `connectionId`. The relays deliver the
  page only the answers to its own ids, and the page's link to the app
  (`studioVoiceLinkOf`, one per channel) hands each to the ask or the
  connection it names.

| The page sends | It hears back |
|---|---|
| `minds:voice-describe` `{ callId, request }` | `minds:voice-offer` `{ callId, offer }` |
| `minds:voice-connect` `{ connectionId, request }` | `minds:voice-connected` `{ connectionId, ok, reason? }` |
| `minds:voice-send` `{ connectionId, message }` | `minds:voice-message` `{ connectionId, message }` |
| `minds:voice-close` `{ connectionId }` | `minds:voice-closed` `{ connectionId, reason }`, for a connection the page did not close |

- A describe starts nothing. The page sends the version of the engine protocol
  it speaks (`ENGINE_PROTOCOL_VERSION` in `workerProtocol.ts`, now `1`) and the
  engine as its own registry pins it (`id`, `repo`, `commit`), and the app
  answers with an offer (`offered: true`, the protocol, `isLoaded`,
  `downloadBytes`) or a refusal with a reason. A page asks it more than once:
  first to choose where its engine runs, and then afresh each time a composer
  asks what a load would cost or what the engine holds.
- A connect is what starts the app's engine. Its connection carries the worker's
  own messages in both directions: a `PageMessage` under `message` of each
  send, and a `WorkerMessage` under `message` of each message heard.
- The page's embed contract endpoint checks every message from the app against
  the contract, the engine protocol's messages and the offer's fields included,
  and drops one that fails before any handler runs. A `StudioVoiceChannel` is
  handed only messages it has checked, so the library reads the service's
  messages and the app's offers as the contract shaped them and does not check
  them again.
- `openStudioVoicePort` makes a connection a port the worker's client already
  speaks to. What the page posts waits until the app answers the connect. A
  refusal, a connect that cannot be sent or goes unanswered for 10 seconds, a
  connection on which the service then says nothing for 10 seconds, a message
  that cannot be copied, and the app closing the connection all reach the client
  as the port's error, which it takes for a lost worker. The wait for
  the service's first message is there because the app answers a connect before
  its service has started: without it, a service that hung while starting would
  hold a load for the 3 minutes a load may go quiet. Every hop copies audio
  rather than moving it, so a job's samples are still the page's after it is
  sent, and can be sent again.
- A page closes its connections to the app's engine when it goes, on its own
  `pagehide`, which a frame's window is told as its iframe is taken out of the
  document. The relays above it close the connections of a frame that goes or
  loads afresh as well, and the app closes one that carries nothing for 15
  minutes. What was pending on a connection the page let go of fails as lost and
  is not held against the app's engine: no load falls back for it, and no job
  counts as one the engine lost. Nothing tried again on the page's way out opens
  another: the page connects anew only once it is asked for the model again, or
  a composer mounts on it, as happens to a page the browser brings back.
- The port is an instance of a class (`MadeEnginePort` in `workerClient.ts`), as
  is the port the library makes over a SharedWorker, and neither may be turned
  back into an object literal with `onmessage: null`. A bundler follows a
  literal's property values, and Rollup (4.63.1) does not take a value handed
  to a promise, through the `resolve` of its executor or `Promise.resolve`, for
  one that leaves its sight. The port's factory reached its user through such a
  promise, so Rollup concluded that nothing ever set the handlers and deleted
  `port.onmessage?.(...)` and `port.onerror?.(...)` as calls on null. That was
  in the chat's build the app first ran: the page connected, the app's engine
  loaded, and the page heard nothing. The source was right, so no test of the
  source could fail; see [As built](#as-built).
- The app's service says `loading` as every load starts, and again once the
  files are in hand, where the page's own worker says it once. The page takes
  each for word that the load is alive and nothing more, so both orders draw the
  same: a download shows only once `progress` comes, and stays shown until
  `ready`.
- A change to a message in `workerProtocol.ts` that an app built for the version
  before could not serve must raise `ENGINE_PROTOCOL_VERSION`; such an app then
  refuses the page, which runs its own worker.

What the app keeps to, on its side:

- A connect is answered at once. It does not wait for the app's engine process
  to load anything.
- `minds:voice-closed` comes at most once for a connection, and never after the
  page's own close. Its reasons are `service_exited` (the app's engine process
  ended or failed), `port_closed` (the far end of the connection closed),
  `idle` (the connection carried nothing for 15 minutes) and `frame_reloaded`
  (the workspace frame loaded a fresh document, and the chrome closed the
  connections opened through it, one of which the page may have opened before
  the frame's load).
- Every describe and connect is answered, with a refusal where the app does not
  act on it.
- `hello` is said at once on a new connection, and `hello` and `ready` name the
  engine by the id the page asked for.
- `unloaded` is said before any `transcribe-error` for an engine that is not
  loaded.

The page does not lean on these to stay whole: a second closing, anything said
after its own close, a connect that goes unanswered, and a service that says
nothing once connected are each handled as above.

### Choosing, and falling back

- **Choosing.** A page whose app has not said it offers its service is on its
  own worker, provisionally, as above. A page whose app offers it asks a describe as its composer
  mounts, and is on the app's engine only when the answer is an offer of the
  protocol it speaks. A refusal, another protocol, and no answer within 5
  seconds each select the page's own worker. The choice is made once, for the
  page's life, so the wait is long enough for an app that is busy starting up;
  an app answers in milliseconds otherwise.
- **Asking again.** What the app's engine holds changes with no word to a page
  that is not connected: the app fetches files, loads its engine, lets it go,
  and ends its process. So every `probe` and every `discover` of a page on the
  app's engine asks a describe afresh. An answer that tells nothing (a refusal,
  none within 5 seconds) is taken for nothing known and nothing
  loaded, for that ask alone: `probe` answers null, nothing is connected to, and
  the page stays on the app's engine. Only a connection or a load that fails
  moves a page to its own worker.
- **No early start.** A page on the app's engine connects when the model is
  asked for, when the app says as a composer mounts that its engine is loaded,
  or when it hears another page on the app's engine ask for the model. A page
  that only opened connects to nothing.
- **Between pages.** A page that asks for the model says so to the workspace's
  other pages, on the `workspace-voice:speech-model` BroadcastChannel, and a
  page that hears it connects, to hear the load. The message names the engine
  asked: `{ type: "speech-model-requested", engineId }` for the page's own
  worker, as it was before there was any other engine, so pages of an earlier
  build still hear it; and the same with `transport: "studio"` for the app's
  engine. A page acts only on a request of the engine it is on. One on the
  app's engine that connected for a request of another page's worker would start
  the app's engine with nobody dictating on it.
- **In flight from the ask.** `request` starts the load at once, and the load
  waits inside itself for the choice of engine while that is still being made.
  A surface that shows a load it asked for therefore shows it from the press,
  and takes the next press for one on that load.
- **Falling back.** A connection the app refuses, one lost before or during a
  load, and a load the app's engine reports as failed each put the page on its
  own worker for the rest of its life. The load that was running goes on there,
  inside the same request, so the person sees the page's own load, its download
  included, and no error.
- **After a load.** The app's engine can be let go under a page: the app
  releases an engine nobody has used for a while, and its process can be
  restarted. A dictation's job then waits for the model: the page asks for the
  load again, on a new connection when the old one was lost, and sends the job
  once the model is loaded. A connection lost while nothing was asked of it
  costs nothing. One lost under two jobs running puts the page on its own
  worker. A lost job stops counting once a job is answered, or once the engine
  has the model loaded again with no job of the page waiting on it. A model
  loaded for a waiting job is that job being tried again, and clears nothing:
  were it to, the count could never reach two.
- **The mic.** `probe` on the page's speech models answers from wherever the
  engine runs: `isDownloaded` and `totalBytes` as the download probe gives
  them, and `isAtHand`, true only for an engine an app keeps with nothing to
  download; or null when the app, asked, tells nothing. A composer draws a
  model at hand as ready, and its load as the start of dictating. Falling back
  changes the answer under a composer that has already drawn from it, so the
  speech models keep the page's own worker's answer under
  `fallBackProbeQueryKey` from then on (null while that worker's store is being
  asked, and nothing for a page that has not fallen back), and a composer that
  observes it draws the mic as the page's own from there. A fall-back under a
  dictation is a download nobody asked for, which the mic cannot show while it
  is the dictation's own control: the chat's composer says so in a notice over
  itself, sized from that answer, until the model is loaded.

## As built

`src/asBuilt.test.ts` tests the library as a bundler leaves it, because a build
has removed code that was right in the source (the ports' calls on their
handlers, above). It builds two entries from `src/testing/` with the Vite the
chat's frontend uses, set as the chat's build sets it (its tree-shaking and
minifier as they come, a production build, module workers), imports what comes
out, and drives that:

- each of the library's own ports, handed on through a promise as the page's
  speech models once handed one on, which is what made the bundler lose sight
  of it: a message and a close, or an error, must reach the handlers put on the
  port. This fails on a port written as an object literal.
- the page's speech models as a page composes them, once as the app has a chat
  page (the app's service handed in, as the chat's page hands it in) and once as
  a browser has it (none, and a shared worker). A load must resolve, the
  engine's going must be heard, and the page must close its connection to the
  app's engine on `pagehide`.

The worker's own bundle is not under test, so the speech runtime is left out of
it, and the two builds add about 0.7 seconds to the suite.

```bash
cd system && npm ci                                    # every frontend's dependencies
cd system/libs/workspace_voice && npx vitest run       # this package's tests
cd system && npm run lint && npm run format:check && npm run typecheck --workspace=libs/workspace_voice
```
