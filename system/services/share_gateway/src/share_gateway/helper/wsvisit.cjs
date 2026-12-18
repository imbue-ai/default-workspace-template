#!/usr/bin/env node
// wsvisit: a visiting agent's helper for one Imbue Studio workspace.
//
// Published in the template repository at the exact version the workspace runs
// (the invite names that address and the file's hash) and served by the
// workspace itself at GET <auth origin>/_agent/helper as a fallback; the join
// answer carries the hash too, and this file warns when its own differs. One
// file, Node 18 or newer, no dependencies: global `fetch` (and `http` for a
// command's stream) talks to the share with the admission token the join
// answered as a bearer on every request,
// `crypto` makes the Ed25519 key whose public half names this agent to the
// workspace (joining again with the same key keeps the same agent id and adds
// the new invite's access to what the agent already holds), and `fs` keeps the
// key and the join answer under ~/.config/imbue-workspace/<workspace domain>/.
// A join is signed with the key, over the address joined at, the code and the
// key's fingerprint, so the workspace knows the key is this helper's own and
// no other workspace can pass the signature on; the private key never leaves
// this machine.
//
//   wsvisit join <auth-origin> <code> [--name <name>]
//   wsvisit run [--cwd <dir>] [--timeout <seconds>] -- <argv...>
//   wsvisit read <path>
//   wsvisit write <path> [--from <file>] [--mode <octal>]
//   wsvisit get <app>/<path> | <url>           an app's answer over the share, with your access attached
//   wsvisit primer | skills [--json] | changes [--since <iso>] | me
//   wsvisit invite [--scope workspace|<app,app>] [--expires-in-days <n>] [--name-hint <text>]
//   --workspace <domain> selects a workspace when several are joined.
//   WSVISIT_GATEWAY_ORIGIN, set for a join, sends this workspace's requests to
//   that address in place of <auth-origin>, for a gateway reached off its own
//   name (the workspace's tests); the join is still signed for <auth-origin>.
//
// `run`, `read` and `write` are answered by the workspace's gateway (POST
// /_agent/run, /_agent/files/read and /_agent/files/write on the auth origin)
// and need access to the whole workspace. `get` sends the admission token to
// an origin of this workspace only, and waits out an app that answers 503 with
// Retry-After while it starts. `skills` and `changes` describe the whole
// workspace, and say so instead of answering an access to named apps.
//
// Two behaviours are the helper's own contract with the agent: it refreshes the
// skills index when its copy is older than a day and prints what changed to
// stderr before the command runs, and when a request fails it re-reads its
// access from the `me` route (which says whether the access was revoked, and
// whether this copy is still the helper the workspace publishes) and retries
// once, unless the request was a command that had already started. A command
// the access this helper last read does not cover is checked the same way
// before it is refused, since the workspace's owner may have changed the
// access since.

"use strict";

const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const os = require("node:os");
const path = require("node:path");

const SKILLS_REFRESH_MS = 24 * 60 * 60 * 1000;
const DEFAULT_RUN_TIMEOUT_SECONDS = 600;
const MAX_RUN_TIMEOUT_SECONDS = 3600;
const REQUEST_TIMEOUT_MS = 60 * 1000;
const RUN_KEEPALIVE_DELAY_MS = 30 * 1000;
// An idle app the shell stopped starts on its first request and answers 503
// with Retry-After until it is up: a second or two, never minutes.
const GET_MAX_RETRIES = 5;
const GET_MAX_RETRY_DELAY_MS = 5000;
const GET_MAX_REDIRECTS = 5;
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);
const EXIT_REVOKED = 77;
const EXIT_USAGE = 64;
const REFUSED_MESSAGE = "the workspace refused this access (revoked, or the workspace moved)";
const APP_ACCESS_ORIENTATION_MESSAGE =
  "not available with app access: the skills index and the changes feed describe the whole workspace, and your access covers named apps only";

// `isRetryable` is false for a failure the self-heal must not answer by running
// the action again: a command whose stream had opened has already run.
class HelperError extends Error {
  constructor(message, exitCode = 1, isRetryable = true) {
    super(message);
    this.exitCode = exitCode;
    this.isRetryable = isRetryable;
    // Whether the access this helper last read is what refused the command, with nothing sent.
    this.isFromHeldAccess = false;
  }
}

// A command the access held on disk does not cover. The owner can change an
// access at any time, so the self-heal reads it again before this is believed.
function heldAccessError(message) {
  const error = new HelperError(message, EXIT_USAGE);
  error.isFromHeldAccess = true;
  return error;
}

function isWorkspaceScope(config) {
  return !config.scope || config.scope === "workspace";
}

function describeScope(scope) {
  return scope === "workspace" || !Array.isArray(scope) ? "the whole workspace" : `these apps: ${scope.join(", ")}`;
}

// The agent's key and its OpenSSH line

function sshString(bytes) {
  const length = Buffer.alloc(4);
  length.writeUInt32BE(bytes.length, 0);
  return Buffer.concat([length, bytes]);
}

function rawPublicKeyFromKeyObject(publicKey) {
  // The raw 32-byte Ed25519 key is the last 32 bytes of the SPKI DER encoding.
  const der = publicKey.export({ type: "spki", format: "der" });
  return der.subarray(der.length - 32);
}

function publicKeyLineFromRaw(raw) {
  const wire = Buffer.concat([sshString(Buffer.from("ssh-ed25519")), sshString(raw)]);
  return `ssh-ed25519 ${wire.toString("base64")}`;
}

// The standard OpenSSH SHA256 fingerprint of a public key line.
function fingerprintOfPublicKeyLine(line) {
  const blob = Buffer.from(line.split(/\s+/)[1], "base64");
  return `SHA256:${crypto.createHash("sha256").update(blob).digest("base64").replace(/=+$/, "")}`;
}

// What a join's proof signs, one field to a line, in the order the gateway
// builds it in (`join_proof_message` in agent_access.py): the audience is the
// auth origin joined at, and the code is hashed exactly as it is sent.
const JOIN_PROOF_CONTEXT = "imbue-workspace-agent-join-v1";

function joinProofMessage(audience, code, publicKeyLine, createdAt) {
  const codeSha256 = crypto.createHash("sha256").update(code, "utf8").digest("hex");
  return [JOIN_PROOF_CONTEXT, audience, codeSha256, fingerprintOfPublicKeyLine(publicKeyLine), String(createdAt)].join(
    "\n",
  );
}

// The proof a join carries that this helper holds the private half of the key
// it presents: made for one workspace's address and one code, so it is no use
// to anyone who would send it anywhere else or with another code.
function joinProof(keypair, audience, code, createdAt) {
  const message = Buffer.from(joinProofMessage(audience, code, keypair.publicKeyLine, createdAt), "utf8");
  const signature = crypto.sign(null, message, crypto.createPrivateKey(keypair.privateKeyPem));
  return { signature: signature.toString("base64"), created_at: createdAt };
}

function generateKeypair() {
  const { privateKey, publicKey } = crypto.generateKeyPairSync("ed25519");
  return {
    privateKeyPem: privateKey.export({ type: "pkcs8", format: "pem" }),
    publicKeyLine: publicKeyLineFromRaw(rawPublicKeyFromKeyObject(publicKey)),
  };
}

// State on disk

function stateRoot() {
  return path.join(process.env.WSVISIT_STATE_DIR || path.join(os.homedir(), ".config", "imbue-workspace"));
}

function workspaceDir(domain) {
  return path.join(stateRoot(), domain);
}

// The token and the private key live here, so the directory is used (read or
// written) only while nobody else can read it.
function requirePrivateDir(dir) {
  const mode = fs.statSync(dir).mode & 0o777;
  if (mode !== 0o700) throw new HelperError(`refusing to use ${dir}: its mode is ${mode.toString(8)}, expected 700`);
}

function ensurePrivateDir(dir) {
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  requirePrivateDir(dir);
}

function loadConfig(domain) {
  const dir = workspaceDir(domain);
  const configPath = path.join(dir, "config.json");
  if (!fs.existsSync(configPath)) return null;
  requirePrivateDir(dir);
  const config = JSON.parse(fs.readFileSync(configPath, "utf8"));
  config.keypair = {
    privateKeyPem: fs.readFileSync(path.join(dir, "key.pem"), "utf8"),
    publicKeyLine: config.public_key_line,
  };
  return config;
}

function saveConfig(config) {
  const dir = workspaceDir(config.workspace.domain);
  ensurePrivateDir(dir);
  const { keypair, ...persisted } = config;
  fs.writeFileSync(path.join(dir, "key.pem"), keypair.privateKeyPem, { mode: 0o600 });
  fs.writeFileSync(path.join(dir, "config.json"), JSON.stringify(persisted, null, 2) + "\n", { mode: 0o600 });
}

function joinedDomains() {
  const root = stateRoot();
  if (!fs.existsSync(root)) return [];
  return fs.readdirSync(root).filter((entry) => fs.existsSync(path.join(root, entry, "config.json")));
}

function resolveConfig(options) {
  const domains = joinedDomains();
  const domain = options.workspace || (domains.length === 1 ? domains[0] : null);
  if (!domain) {
    if (domains.length === 0)
      throw new HelperError("no workspace joined yet; run: wsvisit join <auth-origin> <code>", EXIT_USAGE);
    throw new HelperError(
      `several workspaces are joined; pick one with --workspace: ${domains.join(", ")}`,
      EXIT_USAGE,
    );
  }
  const config = loadConfig(domain);
  if (!config) throw new HelperError(`no workspace ${domain} is joined`, EXIT_USAGE);
  return config;
}

// HTTP

// The share's origins stop answering the moment the workspace is unpublished;
// the grant and the address survive it, so publishing again is all it takes.
const UNREACHABLE_HINT =
  " (the workspace may not be published right now; its owner publishes it from the Share panel, and your access resumes at the same address)";

async function fetchWithTimeout(url, init, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } catch (error) {
    throw new HelperError(`could not reach ${url}: ${error.message}${UNREACHABLE_HINT}`);
  } finally {
    clearTimeout(timer);
  }
}

function gatewayOrigin(config) {
  return config.gateway_origin || config.workspace.auth_origin;
}

async function gatewayJson(config, method, routePath, body, query) {
  const url = new URL(routePath, gatewayOrigin(config));
  if (query)
    for (const [key, value] of Object.entries(query)) if (value !== undefined) url.searchParams.set(key, value);
  const response = await fetchWithTimeout(
    url,
    {
      method,
      headers: { Authorization: `Bearer ${config.token}`, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    },
    REQUEST_TIMEOUT_MS,
  );
  const text = await response.text();
  if (response.status === 403) throw refusedError(jsonAnswer(403, text).detail);
  if (!response.ok) throw new HelperError(`${method} ${routePath} answered ${response.status}: ${text.slice(0, 300)}`);
  return text;
}

// A 403: the access was revoked, or it does not cover what was asked. `me`
// tells the two apart, so the answer's own words are kept for the self-heal.
function refusedError(detail) {
  const error = new HelperError(REFUSED_MESSAGE, EXIT_REVOKED);
  error.refusalDetail = detail || "";
  return error;
}

// The gateway's routes that act with the workspace's own authority (a command,
// a file) answer an access to the whole workspace, and the admission token is
// the whole credential.
function requireWorkspaceScope(config) {
  if (!isWorkspaceScope(config)) {
    throw heldAccessError("this access covers named apps only; it cannot run commands or read and write files");
  }
}

function workspaceRequestHeaders(config) {
  return { Authorization: `Bearer ${config.token}`, "Content-Type": "application/json" };
}

// An answer of the gateway as JSON; `detail` is what a refusal says: its
// `error` or, from anything that is not the gateway's JSON, the start of the
// text.
function jsonAnswer(status, text) {
  let body = null;
  try {
    body = JSON.parse(text);
  } catch (_error) {
    // not JSON; the raw text is the detail
  }
  const isObject = body !== null && typeof body === "object";
  return {
    status,
    isOk: status >= 200 && status < 300,
    body: isObject ? body : {},
    detail: (isObject && typeof body.error === "string" && body.error) || text.slice(0, 300),
  };
}

async function workspaceJson(config, routePath, payload) {
  requireWorkspaceScope(config);
  const response = await fetchWithTimeout(
    new URL(routePath, gatewayOrigin(config)),
    { method: "POST", headers: workspaceRequestHeaders(config), body: JSON.stringify(payload) },
    REQUEST_TIMEOUT_MS,
  );
  const answer = jsonAnswer(response.status, await response.text());
  if (answer.status === 403) throw refusedError(answer.detail);
  return answer;
}

// Node's fetch abandons an answer that stays silent for five minutes, before
// its headers or between two chunks, and a command may print nothing for
// longer than that. A command's stream is therefore asked for with the http
// module, which waits for as long as `idleTimeoutMs` says. Resolves with the
// answer once its headers arrive; the answer is a stream of the body's chunks.
function postForStream(url, headers, body, idleTimeoutMs) {
  return new Promise((resolve, reject) => {
    const transport = url.protocol === "https:" ? https : http;
    const request = transport.request(url, { method: "POST", headers }, resolve);
    request.setTimeout(idleTimeoutMs, () =>
      request.destroy(new Error(`nothing arrived for ${Math.round(idleTimeoutMs / 1000)} seconds`)),
    );
    // Probes keep a network path that forgets idle connections from forgetting a quiet command's.
    request.on("socket", (socket) => socket.setKeepAlive(true, RUN_KEEPALIVE_DELAY_MS));
    request.on("error", reject);
    request.end(body);
  });
}

async function streamText(stream) {
  const parts = [];
  for await (const part of stream) parts.push(part);
  return Buffer.concat(parts).toString("utf8");
}

// The stream of a command the gateway has started, or the error its refusal is.
async function openRunStream(config, payload, idleTimeoutMs) {
  requireWorkspaceScope(config);
  const url = new URL("/_agent/run", gatewayOrigin(config));
  let response;
  try {
    response = await postForStream(url, workspaceRequestHeaders(config), JSON.stringify(payload), idleTimeoutMs);
  } catch (error) {
    // No answer does not show that the command never started, since the
    // answer's headers travel with the command's first line.
    throw new HelperError(`could not reach ${url}: ${error.message}${UNREACHABLE_HINT}`, 1, false);
  }
  if (response.statusCode === 200) return response;
  const answer = jsonAnswer(response.statusCode, await streamText(response));
  if (answer.status === 403) throw refusedError(answer.detail);
  // The gateway refuses a run before it starts the command, with a 4xx. A 5xx
  // may be a proxy on the way giving up on a command that had started and not
  // yet printed its first line, so it is not answered by running it again.
  if (answer.status >= 500) {
    throw refusalError("run", { ...answer, detail: `${answer.detail} (the command may have started)` }, false);
  }
  throw refusalError("run", answer);
}

// A 400 or a 413 says the request itself was wrong, which is the caller's to
// fix, so it ends as a usage error and is never retried. Any other refusal is
// retried unless `isRetryable` says that asking again could repeat its work.
function refusalError(what, answer, isRetryable = true) {
  const isCallersToFix = answer.status === 400 || answer.status === 413;
  return new HelperError(
    `${what} answered ${answer.status}: ${answer.detail}`,
    isCallersToFix ? EXIT_USAGE : 1,
    isRetryable,
  );
}

// The access as the workspace holds it now, kept on disk. A 403 from `me`
// means the grant itself is gone.
async function refreshAccess(config) {
  let me;
  try {
    me = JSON.parse(await gatewayJson(config, "GET", "/_agent/me"));
  } catch (error) {
    if (error instanceof HelperError && error.exitCode === EXIT_REVOKED) {
      throw new HelperError("your access to this workspace was revoked", EXIT_REVOKED);
    }
    throw error;
  }
  Object.assign(config, {
    apps: me.apps,
    scope: me.scope,
    helper: me.helper,
    workspace: { ...config.workspace, ...me.workspace },
  });
  saveConfig(config);
  return me;
}

// A failed request heals by re-reading `me` and retrying once. The answer
// refreshes what this helper holds about the workspace (its apps and their
// origins, the scope of the access) and says whether this copy is still the
// helper the workspace publishes. A failure that is not retryable (a command that had already started)
// still refreshes, so the next command works, but is reported rather than run
// again. A usage error is the caller's to fix and heals nothing, except one
// that came from the access held on disk, which may be behind the workspace's.
async function withRecovery(config, action) {
  try {
    return await action(config);
  } catch (error) {
    if (!(error instanceof HelperError) || (error.exitCode === EXIT_USAGE && !error.isFromHeldAccess)) throw error;
    let me;
    try {
      me = await refreshAccess(config);
    } catch (meError) {
      if (meError instanceof HelperError && meError.exitCode === EXIT_REVOKED) throw meError;
      throw error;
    }
    warnIfHelperDiffers(me.helper);
    if (!error.isRetryable) {
      process.stderr.write(
        "wsvisit: refreshed what the workspace says about this access; the next command will use it\n",
      );
      throw error;
    }
    process.stderr.write("wsvisit: refreshed what the workspace says about this access and retrying\n");
    try {
      return await action(config);
    } catch (retryError) {
      // `me` has just answered, so the access stands: this refusal is about what it covers.
      if (retryError instanceof HelperError && retryError.exitCode === EXIT_REVOKED) {
        const detail = retryError.refusalDetail ? `: ${retryError.refusalDetail}` : "";
        throw new HelperError(`your access (${describeScope(config.scope)}) does not cover this request${detail}`);
      }
      throw retryError;
    }
  }
}

// The helper the workspace publishes

function ownHelperSha256() {
  return crypto.createHash("sha256").update(fs.readFileSync(__filename)).digest("hex");
}

// A line for stderr when this file is not the helper the workspace publishes
// (another template version, or a copy altered in transit), or null when it
// is or the workspace did not say.
function helperMismatchNotice(helperInfo, ownSha256) {
  if (!helperInfo || typeof helperInfo.sha256 !== "string" || !helperInfo.sha256) return null;
  if (helperInfo.sha256 === ownSha256) return null;
  const published = `${helperInfo.sha256.slice(0, 12)}, template ${helperInfo.version || "unknown"}`;
  const where = helperInfo.source_url ? ` reinstall it from ${helperInfo.source_url}` : " reinstall it";
  return `wsvisit: this copy of the helper (${ownSha256.slice(0, 12)}) is not the one the workspace publishes (${published});${where}`;
}

function warnIfHelperDiffers(helperInfo) {
  const notice = helperMismatchNotice(helperInfo, ownHelperSha256());
  if (notice) process.stderr.write(notice + "\n");
}

// Orientation

function skillHashes(index) {
  const hashes = {};
  for (const skill of index.skills || []) hashes[skill.name] = skill.sha256;
  return hashes;
}

function describeSkillChanges(previous, current) {
  const lines = [];
  for (const name of Object.keys(current)) if (!(name in previous)) lines.push(`  new skill: ${name}`);
  for (const name of Object.keys(previous)) if (!(name in current)) lines.push(`  removed skill: ${name}`);
  for (const name of Object.keys(current))
    if (name in previous && previous[name] !== current[name]) lines.push(`  changed skill: ${name}`);
  return lines;
}

// Null for an access to named apps, which the workspace serves no skills index.
async function refreshSkills(config, isForced) {
  if (!isWorkspaceScope(config)) return null;
  const fetchedAt = config.skills_fetched_at ? Date.parse(config.skills_fetched_at) : 0;
  if (!isForced && Date.now() - fetchedAt < SKILLS_REFRESH_MS) return null;
  const index = JSON.parse(await gatewayJson(config, "GET", "/_agent/skills"));
  const previous = config.skill_hashes || {};
  const current = skillHashes(index);
  const changeLines = describeSkillChanges(previous, current);
  let changesCount = 0;
  if (config.skills_fetched_at) {
    const feed = JSON.parse(
      await gatewayJson(config, "GET", "/_agent/changes", undefined, { since: config.skills_fetched_at }),
    );
    changesCount = (feed.commits || []).length;
  }
  config.skill_hashes = current;
  config.skills_fetched_at = new Date().toISOString();
  saveConfig(config);
  if (!isForced) {
    const banner = ["wsvisit: the skills index was refreshed (it was older than a day)."];
    if (changeLines.length) banner.push(...changeLines);
    else banner.push("  no skill changed");
    if (changesCount)
      banner.push(`  ${changesCount} change(s) in the workspace since you last looked; see: wsvisit changes`);
    banner.push("  read a changed skill before doing the work it covers: wsvisit skills");
    process.stderr.write(banner.join("\n") + "\n");
  }
  return index;
}

// Commands

function parseArgs(argv) {
  const options = {};
  const positional = [];
  let rest = null;
  for (let index = 0; index < argv.length; index += 1) {
    const argument = argv[index];
    if (rest !== null) {
      rest.push(argument);
    } else if (argument === "--") {
      rest = [];
    } else if (argument.startsWith("--")) {
      const key = argument.slice(2);
      const next = argv[index + 1];
      if (next === undefined || next.startsWith("--")) {
        options[key] = true;
      } else {
        options[key] = next;
        index += 1;
      }
    } else {
      positional.push(argument);
    }
  }
  return { options, positional, rest: rest || [] };
}

async function commandJoin(positional, options) {
  const [authOrigin, code] = positional;
  if (!authOrigin || !code)
    throw new HelperError("usage: wsvisit join <auth-origin> <code> [--name <name>]", EXIT_USAGE);
  const audience = new URL(authOrigin).origin;
  const origin = (process.env.WSVISIT_GATEWAY_ORIGIN || audience).replace(/\/+$/, "");
  const domain = new URL(audience).hostname.split(".").slice(1).join(".");
  const existing = loadConfig(domain);
  const keypair = existing ? existing.keypair : generateKeypair();
  const name = options.name || existing?.name || `${os.userInfo().username}@${os.hostname()}`;
  const proof = joinProof(keypair, audience, code, Math.floor(Date.now() / 1000));
  const response = await fetchWithTimeout(
    `${origin}/_agent/join`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, public_key: keypair.publicKeyLine, name, proof }),
    },
    REQUEST_TIMEOUT_MS,
  );
  const text = await response.text();
  if (!response.ok) {
    let message = text.slice(0, 300);
    try {
      message = JSON.parse(text).error || message;
    } catch (_error) {
      // not JSON; the raw text is the message
    }
    throw new HelperError(`join refused (${response.status}): ${message}`);
  }
  const answer = JSON.parse(text);
  const config = {
    ...answer,
    gateway_origin: origin,
    public_key_line: keypair.publicKeyLine,
    keypair,
    joined_at: new Date().toISOString(),
  };
  saveConfig(config);
  warnIfHelperDiffers(answer.helper);
  await refreshSkills(config, true);
  process.stderr.write(
    `wsvisit: joined ${config.workspace.display_name || domain} as ${config.name} (${config.agent_id})\n`,
  );
  process.stderr.write(joinedAccessNotice(answer) + "\n");
  process.stdout.write(await gatewayJson(config, "GET", "/_agent/primer"));
}

// What the agent holds after a join. A join from a machine that had joined
// before adds the invite to the access it had, so the invite alone does not say.
function joinedAccessNotice(answer) {
  const access = `wsvisit: your access now covers ${describeScope(answer.scope)}`;
  if (!answer.is_merged) return access;
  return `${access} (this machine had already joined this workspace, so the invite was added to the access it had)`;
}

// `--timeout` given without a value parses as `true`, which Number() reads as 1.
function runTimeoutSeconds(options) {
  if (options.timeout === undefined) return DEFAULT_RUN_TIMEOUT_SECONDS;
  const seconds = Number(options.timeout);
  if (options.timeout === true || !Number.isFinite(seconds) || seconds <= 0) {
    throw new HelperError("--timeout takes a positive number of seconds", EXIT_USAGE);
  }
  return Math.min(seconds, MAX_RUN_TIMEOUT_SECONDS);
}

// Same shape as `--timeout`: a bare flag reads as 1 and a word as NaN, which
// JSON would send as null (no expiry at all).
function inviteGrantLifetimeDays(options) {
  const raw = options["expires-in-days"];
  if (raw === undefined) return undefined;
  const days = Number(raw);
  if (raw === true || !Number.isFinite(days) || days <= 0) {
    throw new HelperError("--expires-in-days takes a positive number of days", EXIT_USAGE);
  }
  return days;
}

async function commandRun(config, options, rest) {
  if (!rest.length)
    throw new HelperError("usage: wsvisit run [--cwd <dir>] [--timeout <seconds>] -- <command...>", EXIT_USAGE);
  await refreshSkills(config, false);
  const timeoutSeconds = runTimeoutSeconds(options);
  const payload = { command: rest, timeout_seconds: timeoutSeconds };
  if (options.cwd) payload.cwd = options.cwd;
  return withRecovery(config, async (current) => {
    // The gateway ends the command at its timeout, so silence for longer than that is a dead connection.
    const stream = await openRunStream(current, payload, (timeoutSeconds + 60) * 1000);
    return consumeRunStream(stream, process.stdout, process.stderr);
  });
}

// The stream is one JSON line per line of the command's output and a last one
// with its exit. Once it has opened the command has run, so nothing that goes
// wrong from here on may be answered by running it again.
async function consumeRunStream(stream, stdout, stderr) {
  const chunks = stream[Symbol.asyncIterator]();
  let pending = Buffer.alloc(0);
  let exitEvent = null;
  const handleLine = (lineBuffer) => {
    const line = lineBuffer.toString("utf8");
    if (!line.trim()) return;
    const event = JSON.parse(line);
    if (event.type === "stdout") stdout.write(event.data || "");
    else if (event.type === "stderr") stderr.write(event.data || "");
    else if (event.type === "exit") exitEvent = event;
  };
  for (;;) {
    let step;
    try {
      step = await chunks.next();
    } catch (error) {
      throw new HelperError(`the connection dropped while the command was running: ${error.message}`, 1, false);
    }
    if (step.done) break;
    pending = Buffer.concat([pending, Buffer.from(step.value)]);
    let newline;
    while ((newline = pending.indexOf(0x0a)) >= 0) {
      handleLine(pending.subarray(0, newline));
      pending = pending.subarray(newline + 1);
    }
  }
  if (pending.length) handleLine(pending);
  if (exitEvent === null) {
    throw new HelperError(
      "the run's stream ended before the command's exit was reported; its output above may be incomplete",
      1,
      false,
    );
  }
  return runExitCode(exitEvent, stderr);
}

// The exit code this process ends with for a run's last event. A command that
// has none of its own (it ran out of time, or never started) ends as 1, with
// the reason on stderr.
function runExitCode(exitEvent, stderr) {
  if (typeof exitEvent.code === "number") return exitEvent.code;
  if (exitEvent.timed_out) stderr.write("wsvisit: the command ran out of time and was stopped\n");
  else if (exitEvent.error) stderr.write(`wsvisit: the command could not be started: ${exitEvent.error}\n`);
  return 1;
}

async function commandRead(config, positional) {
  const [filePath] = positional;
  if (!filePath) throw new HelperError("usage: wsvisit read <path>", EXIT_USAGE);
  await refreshSkills(config, false);
  return withRecovery(config, async (current) => {
    const answer = await workspaceJson(current, "/_agent/files/read", { path: filePath });
    // A 404 that does not say so is not about the file: it is a workspace that does not serve the route.
    if (answer.status === 404 && answer.body.exists === false) {
      throw new HelperError(`no such file in the workspace: ${filePath}`, EXIT_USAGE);
    }
    if (!answer.isOk) throw refusalError("read", answer);
    process.stdout.write(Buffer.from(answer.body.content_b64 || "", "base64"));
    return 0;
  });
}

async function commandWrite(config, positional, options) {
  const [filePath] = positional;
  if (!filePath) throw new HelperError("usage: wsvisit write <path> [--from <file>] [--mode <octal>]", EXIT_USAGE);
  await refreshSkills(config, false);
  const content = options.from ? fs.readFileSync(options.from) : fs.readFileSync(0);
  const payload = { path: filePath, content_b64: content.toString("base64") };
  if (options.mode) payload.mode = String(options.mode);
  return withRecovery(config, async (current) => {
    const answer = await workspaceJson(current, "/_agent/files/write", payload);
    if (!answer.isOk) throw refusalError("write", answer);
    return 0;
  });
}

async function commandPrimer(config) {
  process.stdout.write(
    await gatewayJson(config, "GET", "/_agent/primer", undefined, { since: config.skills_fetched_at }),
  );
  return 0;
}

// Whether the access covers named apps only, as the workspace holds it now:
// what is held on disk is read again before it is believed.
async function isLimitedToApps(config) {
  if (isWorkspaceScope(config)) return false;
  await refreshAccess(config);
  return !isWorkspaceScope(config);
}

async function commandSkills(config, options) {
  if (await isLimitedToApps(config)) {
    const note = `The skills index is ${APP_ACCESS_ORIENTATION_MESSAGE}.`;
    process.stdout.write(options.json ? JSON.stringify({ skills: [], note }, null, 2) + "\n" : note + "\n");
    return 0;
  }
  const index = await refreshSkills(config, true);
  if (options.json) {
    process.stdout.write(JSON.stringify(index, null, 2) + "\n");
    return 0;
  }
  const lines = [
    `Skills of ${config.workspace.display_name || config.workspace.domain} (template ${index.template_ref}):`,
  ];
  for (const skill of index.skills || []) lines.push(`  ${skill.name}: ${skill.description}  [${skill.path}]`);
  lines.push("Read a skill with: wsvisit read <path>");
  process.stdout.write(lines.join("\n") + "\n");
  return 0;
}

async function commandChanges(config, options) {
  if (await isLimitedToApps(config)) {
    process.stdout.write(`The changes feed is ${APP_ACCESS_ORIENTATION_MESSAGE}.\n`);
    return 0;
  }
  const since = options.since || config.skills_fetched_at;
  process.stdout.write(await gatewayJson(config, "GET", "/_agent/changes", undefined, { since }));
  process.stdout.write("\n");
  return 0;
}

// Apps over the share

// The origins the admission token may be sent to: the workspace's own.
function workspaceOrigins(config) {
  const origins = new Set([gatewayOrigin(config)]);
  if (config.workspace && config.workspace.auth_origin) origins.add(config.workspace.auth_origin);
  for (const app of config.apps || []) if (app.origin) origins.add(app.origin);
  return origins;
}

// `<app>/<path>` names a registered app by its name; a full URL must be on one
// of the workspace's origins, since the token goes with the request.
function resolveGetUrl(config, target) {
  if (!target) throw new HelperError("usage: wsvisit get <app>/<path> | <url>", EXIT_USAGE);
  if (/^https?:\/\//.test(target)) {
    const url = new URL(target);
    if (!workspaceOrigins(config).has(url.origin)) {
      throw heldAccessError(`${url.origin} is not one of this workspace's origins, so your access is not sent there`);
    }
    return url;
  }
  const slash = target.indexOf("/");
  const appName = slash === -1 ? target : target.slice(0, slash);
  const routePath = slash === -1 ? "/" : target.slice(slash);
  const app = (config.apps || []).find((entry) => entry.name === appName);
  if (!app) {
    const names = (config.apps || []).map((entry) => entry.name).join(", ") || "(none)";
    throw heldAccessError(`no app named ${appName} in your access; the apps are: ${names}`);
  }
  return new URL(routePath, app.origin);
}

// How long a 503 asks to be waited out, bounded; null when the answer is not
// one to retry.
function retryDelayMs(status, retryAfterHeader) {
  if (status !== 503) return null;
  const header = retryAfterHeader === null || retryAfterHeader === undefined ? "" : String(retryAfterHeader).trim();
  const seconds = header === "" ? NaN : Number(header);
  if (!Number.isFinite(seconds) || seconds < 0) return 1000;
  return Math.min(seconds * 1000, GET_MAX_RETRY_DELAY_MS);
}

// Redirects are followed by hand, each hop checked against `origins` before
// the request (and the bearer in it) goes there: fetch's own following would
// take it wherever Location points.
async function fetchWithinOrigins(url, init, timeoutMs, origins) {
  let current = new URL(url);
  for (let hop = 0; ; hop += 1) {
    const response = await fetchWithTimeout(current, { ...init, redirect: "manual" }, timeoutMs);
    const location = response.headers.get("location");
    if (!REDIRECT_STATUSES.has(response.status) || !location) return response;
    await response.arrayBuffer();
    if (hop >= GET_MAX_REDIRECTS) throw new HelperError(`GET ${url} redirected more than ${GET_MAX_REDIRECTS} times`);
    const next = new URL(location, current);
    if (!origins.has(next.origin)) {
      throw new HelperError(
        `GET ${current} redirects to ${next.origin}, which is not one of this workspace's origins, so your access is not sent there`,
      );
    }
    current = next;
  }
}

async function fetchWaitingForTheApp(url, init, timeoutMs, origins, maxRetries = GET_MAX_RETRIES) {
  let response = await fetchWithinOrigins(url, init, timeoutMs, origins);
  for (let attempt = 0; attempt < maxRetries; attempt += 1) {
    const delay = retryDelayMs(response.status, response.headers.get("retry-after"));
    if (delay === null) break;
    await response.arrayBuffer();
    await new Promise((resolve) => setTimeout(resolve, delay));
    response = await fetchWithinOrigins(url, init, timeoutMs, origins);
  }
  return response;
}

async function commandGet(config, positional) {
  return withRecovery(config, async (current) => {
    const url = resolveGetUrl(current, positional[0]);
    const response = await fetchWaitingForTheApp(
      url,
      {
        method: "GET",
        headers: { Authorization: `Bearer ${current.token}`, Accept: "application/json, text/*;q=0.9, */*;q=0.8" },
      },
      REQUEST_TIMEOUT_MS,
      workspaceOrigins(current),
    );
    const body = Buffer.from(await response.arrayBuffer());
    if (response.status === 403) throw refusedError(jsonAnswer(403, body.toString("utf8")).detail);
    if (!response.ok)
      throw new HelperError(`GET ${url} answered ${response.status}: ${body.toString("utf8").slice(0, 300)}`);
    process.stdout.write(body);
    return 0;
  });
}

async function commandMe(config) {
  const me = await refreshAccess(config);
  process.stdout.write(JSON.stringify(me, null, 2) + "\n");
  return 0;
}

function commandInvite(config, options) {
  return withRecovery(config, (current) => sendInvite(current, options));
}

async function sendInvite(config, options) {
  if (config.scope !== "workspace") {
    throw heldAccessError("inviting needs access to the whole workspace; this access covers named apps only");
  }
  const body = {};
  if (options.scope && options.scope !== "workspace")
    body.scope = String(options.scope)
      .split(",")
      .map((name) => name.trim())
      .filter(Boolean);
  else body.scope = "workspace";
  const expiresInDays = inviteGrantLifetimeDays(options);
  if (expiresInDays !== undefined) body.expires_in_days = expiresInDays;
  if (options["name-hint"]) body.name_hint = String(options["name-hint"]);
  const answer = JSON.parse(await gatewayJson(config, "POST", "/_agent/invites", body));
  process.stdout.write(answer.instructions);
  return 0;
}

// The usage is this file's own header comment: every `//` line after the
// shebang up to the first blank line.
function usageText() {
  const lines = [];
  for (const line of fs.readFileSync(__filename, "utf8").split("\n").slice(1)) {
    if (!line.startsWith("//")) break;
    lines.push(line.replace(/^\/\/ ?/, ""));
  }
  return lines.join("\n");
}

async function main(argv) {
  const { options, positional, rest } = parseArgs(argv);
  const [command, ...commandPositional] = positional;
  if (!command || command === "help" || options.help) {
    process.stdout.write(usageText() + "\n");
    return 0;
  }
  if (command === "join") {
    await commandJoin(commandPositional, options);
    return 0;
  }
  const config = resolveConfig(options);
  switch (command) {
    case "run":
      return commandRun(config, options, rest);
    case "read":
      return commandRead(config, commandPositional);
    case "write":
      return commandWrite(config, commandPositional, options);
    case "primer":
      return commandPrimer(config);
    case "skills":
      return commandSkills(config, options);
    case "changes":
      return commandChanges(config, options);
    case "get":
      return commandGet(config, commandPositional);
    case "me":
      return commandMe(config);
    case "invite":
      return commandInvite(config, options);
    default:
      throw new HelperError(`unknown command: ${command}`, EXIT_USAGE);
  }
}

// A write to a pipe is asynchronous on macOS, and process.exit does not wait
// for it; an empty write's callback runs once everything queued before it has
// gone out.
function flushStandardStreams() {
  return Promise.all(
    [process.stdout, process.stderr].map((stream) => new Promise((resolve) => stream.write("", resolve))),
  );
}

async function exitWith(exitCode) {
  await flushStandardStreams();
  process.exit(exitCode);
}

if (require.main === module) {
  main(process.argv.slice(2)).then(
    (exitCode) => exitWith(typeof exitCode === "number" ? exitCode : 0),
    (error) => {
      process.stderr.write(`wsvisit: ${error.message}\n`);
      return exitWith(error instanceof HelperError ? error.exitCode : 1);
    },
  );
}

module.exports = {
  HelperError,
  commandChanges,
  commandGet,
  commandInvite,
  commandSkills,
  consumeRunStream,
  describeSkillChanges,
  fetchWaitingForTheApp,
  fetchWithTimeout,
  fetchWithinOrigins,
  generateKeypair,
  helperMismatchNotice,
  inviteGrantLifetimeDays,
  joinProof,
  joinProofMessage,
  joinedAccessNotice,
  jsonAnswer,
  loadConfig,
  openRunStream,
  parseArgs,
  publicKeyLineFromRaw,
  refusalError,
  resolveGetUrl,
  retryDelayMs,
  runExitCode,
  runTimeoutSeconds,
  withRecovery,
  workspaceJson,
};
