/**
 * The engine registry: every speech engine dictation can run, with the files each needs and where they come from
 * (the workspace-voice-input spec, D2 and D6), and the engine each kind of device runs by default (D9). The
 * engines are data, ``voice_models.json``, read and checked here once at load; the only code an engine needs is
 * its runtime adapter, which the worker alone imports.
 *
 * Every engine runs its 8-bit weights on WebAssembly, on every device (D10). Every file is named by a Hugging Face
 * commit, so the same bytes come down every time, and carries the size and SHA-256 the download is checked against
 * (``download.ts``).
 */

import registry from "./voice_models.json";

export type EngineId = string;

/** The kind of device an engine may be offered on (the spec's D9: a phone is offered only what fits it). */
export type DeviceClass = "desktop" | "touch";

/** The runtime an engine's adapter is written against. */
export type EngineRuntime = "transformers-js";

/** The weights' precision, in the runtime's vocabulary: 8-bit, the only weights dictation runs (the spec's D10). */
export type Dtype = "q8" | "int8" | "uint8";

/** One file of an engine, downloaded from Hugging Face at the engine's commit and checked against its hash. */
export interface PinnedFile {
  /** The path inside the model repository, which is also the path the runtime asks for. */
  readonly path: string;
  readonly sha256: string;
  readonly bytes: number;
}

export interface EngineLicence {
  readonly name: string;
  readonly attribution: string | null;
}

export interface EngineSpec {
  readonly id: EngineId;
  readonly displayName: string;
  readonly runtime: EngineRuntime;
  /** The Hugging Face repository the files come from. */
  readonly repo: string;
  /** The commit every file is taken at. */
  readonly commit: string;
  readonly dtype: Dtype;
  /** Every file the engine needs: its configuration, its tokenizer, and its weights. */
  readonly files: readonly PinnedFile[];
  /** The most audio one call may carry; sizes the streaming window. */
  readonly maxSecondsPerCall: number;
  readonly emitsWordTimestamps: boolean;
  /** The decoder's output cap per second of audio, for a sequence-to-sequence model that can run away; null for
   *  a model that cannot. */
  readonly maxTokensPerSecond: number | null;
  readonly licence: EngineLicence;
  readonly devices: readonly DeviceClass[];
}

export interface EngineRegistry {
  readonly engines: readonly EngineSpec[];
  /** The engine a page runs on each kind of device unless the browser's override names another: a phone or
   *  tablet is given the lightest engine that fits it (the spec's D9). */
  readonly defaults: Readonly<Record<DeviceClass, EngineId>>;
}

const SHA256_HEX = /^[0-9a-f]{64}$/;
const COMMIT_HEX = /^[0-9a-f]{40}$/;
const DTYPES: readonly Dtype[] = ["q8", "int8", "uint8"];
const DEVICE_CLASSES: readonly DeviceClass[] = ["desktop", "touch"];
const RUNTIMES: readonly EngineRuntime[] = ["transformers-js"];

export class EngineRegistryError extends Error {}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asString(value: unknown, what: string): string {
  if (typeof value !== "string" || value === "") throw new EngineRegistryError(`${what} must be a non-empty string`);
  return value;
}

function asPositiveNumber(value: unknown, what: string): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) {
    throw new EngineRegistryError(`${what} must be a positive number`);
  }
  return value;
}

function asOneOf<T extends string>(value: unknown, allowed: readonly T[], what: string): T {
  const found = allowed.find((candidate) => candidate === value);
  if (found === undefined) throw new EngineRegistryError(`${what} must be one of ${allowed.join(", ")}`);
  return found;
}

function parsePinnedFile(raw: unknown, what: string): PinnedFile {
  if (!isRecord(raw)) throw new EngineRegistryError(`${what} must be a table`);
  const sha256 = asString(raw.sha256, `${what}.sha256`);
  if (!SHA256_HEX.test(sha256)) throw new EngineRegistryError(`${what}.sha256 must be 64 lowercase hex digits`);
  const bytes = asPositiveNumber(raw.bytes, `${what}.bytes`);
  if (!Number.isInteger(bytes)) throw new EngineRegistryError(`${what}.bytes must be an integer`);
  return { path: asString(raw.path, `${what}.path`), sha256, bytes };
}

function parseFiles(raw: unknown, what: string): PinnedFile[] {
  if (!Array.isArray(raw)) throw new EngineRegistryError(`${what} must be an array`);
  return raw.map((file, index) => parsePinnedFile(file, `${what}[${index}]`));
}

function parseEngine(raw: unknown, what: string): EngineSpec {
  if (!isRecord(raw)) throw new EngineRegistryError(`${what} must be a table`);
  const id = asString(raw.id, `${what}.id`);
  const commit = asString(raw.commit, `${what}.commit`);
  if (!COMMIT_HEX.test(commit)) throw new EngineRegistryError(`${what}.commit must be a full commit hash`);
  const files = parseFiles(raw.files, `${what}.files`);
  const paths = files.map((file) => file.path);
  if (new Set(paths).size !== paths.length) throw new EngineRegistryError(`${what} names one file twice`);
  if (!isRecord(raw.licence)) throw new EngineRegistryError(`${what}.licence must be a table`);
  if (!Array.isArray(raw.devices) || raw.devices.length === 0) {
    throw new EngineRegistryError(`${what}.devices must name at least one kind of device`);
  }
  const maxTokensPerSecond = raw.maxTokensPerSecond;
  return {
    id,
    displayName: asString(raw.displayName, `${what}.displayName`),
    runtime: asOneOf(raw.runtime, RUNTIMES, `${what}.runtime`),
    repo: asString(raw.repo, `${what}.repo`),
    commit,
    dtype: asOneOf(raw.dtype, DTYPES, `${what}.dtype`),
    files,
    maxSecondsPerCall: asPositiveNumber(raw.maxSecondsPerCall, `${what}.maxSecondsPerCall`),
    emitsWordTimestamps: raw.emitsWordTimestamps === true,
    maxTokensPerSecond:
      maxTokensPerSecond === null ? null : asPositiveNumber(maxTokensPerSecond, `${what}.maxTokensPerSecond`),
    licence: {
      name: asString(raw.licence.name, `${what}.licence.name`),
      attribution:
        raw.licence.attribution === null ? null : asString(raw.licence.attribution, `${what}.licence.attribution`),
    },
    devices: raw.devices.map((device, index) => asOneOf(device, DEVICE_CLASSES, `${what}.devices[${index}]`)),
  };
}

function parseDefault(
  raw: Record<string, unknown>,
  engines: readonly EngineSpec[],
  deviceClass: DeviceClass,
): EngineId {
  const id = asString(raw[deviceClass], `defaults.${deviceClass}`);
  const spec = engines.find((engine) => engine.id === id);
  if (spec === undefined) {
    throw new EngineRegistryError(
      `defaults.${deviceClass} names ${JSON.stringify(id)}, which is not a registered engine`,
    );
  }
  if (!spec.devices.includes(deviceClass)) {
    throw new EngineRegistryError(
      `defaults.${deviceClass} names ${spec.displayName}, which is not offered on ${deviceClass} devices`,
    );
  }
  return id;
}

/** The registry as ``voice_models.json`` declares it, checked once; a malformed registry fails the module load. */
export function parseEngineRegistry(raw: unknown): EngineRegistry {
  if (!isRecord(raw) || !Array.isArray(raw.engines)) throw new EngineRegistryError("the registry must list engines");
  const engines = raw.engines.map((engine, index) => parseEngine(engine, `engines[${index}]`));
  const ids = engines.map((engine) => engine.id);
  if (new Set(ids).size !== ids.length) throw new EngineRegistryError("two engines share an id");
  if (!isRecord(raw.defaults)) {
    throw new EngineRegistryError("the registry's defaults must name an engine for each kind of device");
  }
  return {
    engines,
    defaults: {
      desktop: parseDefault(raw.defaults, engines, "desktop"),
      touch: parseDefault(raw.defaults, engines, "touch"),
    },
  };
}

const REGISTRY: EngineRegistry = parseEngineRegistry(registry);

export const ENGINES: readonly EngineSpec[] = REGISTRY.engines;

/** The engine a page on a ``deviceClass`` device runs unless the browser's override names another. */
export function defaultEngineId(deviceClass: DeviceClass): EngineId {
  return REGISTRY.defaults[deviceClass];
}

/** The engine named ``id``; a name the registry does not know is a programming error. */
export function engineSpec(id: EngineId): EngineSpec {
  const spec = ENGINES.find((candidate) => candidate.id === id);
  if (spec === undefined) throw new EngineRegistryError(`no engine is registered as ${JSON.stringify(id)}`);
  return spec;
}

/** The bytes an engine downloads. */
export function engineBytes(spec: EngineSpec): number {
  return spec.files.reduce((total, file) => total + file.bytes, 0);
}

/** Where every file of the engine, at any commit, is downloaded from. */
export function engineFileUrlPrefix(spec: EngineSpec): string {
  return `https://huggingface.co/${spec.repo}/`;
}

/** The URL a file is downloaded from: the repository at the engine's commit, never a moving branch. */
export function pinnedFileUrl(spec: EngineSpec, file: PinnedFile): string {
  return `${engineFileUrlPrefix(spec)}resolve/${spec.commit}/${file.path}`;
}

/** The window the streaming turn keeps for an engine: cut at a pause past the soft cap, and by force at the hard
 *  cap, which is the most audio one call may carry (the spec's D3). */
export function engineWindowSeconds(spec: EngineSpec): { softCapSeconds: number; hardCapSeconds: number } {
  return { softCapSeconds: Math.max(1, spec.maxSecondsPerCall - 10), hardCapSeconds: spec.maxSecondsPerCall };
}

/** The decoder cap for ``seconds`` of audio on a sequence-to-sequence engine, or null for one that needs none:
 *  ``max(16, ceil(seconds * maxTokensPerSecond) + 10)``, so sub-second audio still gets a sentence's worth of
 *  tokens (the runtime's own ``floor(seconds) * 6`` gives it one). */
export function maxTokensFor(spec: EngineSpec, seconds: number): number | null {
  if (spec.maxTokensPerSecond === null) return null;
  return Math.max(16, Math.ceil(seconds * spec.maxTokensPerSecond) + 10);
}
