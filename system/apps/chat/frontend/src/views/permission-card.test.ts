import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as embedContract from "@minds/embed-contract";

// apiUrl reads the base path from a <meta> tag, which vitest's node environment
// has no document for; identity keeps the fetched URLs the bare /api paths.
vi.mock("@imbue/workspace-ui/src/base-path", () => ({ apiUrl: (path: string) => path }));

import { resetEmbedEndpointForTesting } from "@imbue/workspace-ui/src/embed";
import type { ToolCall, ToolResultEvent } from "../models/Response";
import { resetCloudConnectionsOffersForTesting, seedCloudConnectionsOffer } from "./cloud-connections-offer";
import type { ScopeInfo } from "./latchkey-scope-info";
import type { PermissionResolution } from "./message-classification";
import {
  CloudConnectionsDialog,
  connectorSummary,
  isCloudConnectionsDialogOpen,
  resetCloudConnectionsDialogForTesting,
} from "./CloudConnectionsDialog";
import type { CloudConnectionsOffer } from "./cloud-connections-offer";
import {
  PermissionCard,
  isFiledPermissionRequest,
  initShellPermissionResolutions,
  notePermissionResolutions,
  openPermissionRequest,
  parsePermissionRequest,
  renderPermissionCard,
  requestedServiceOf,
  resetShellPermissionResolutionsForTesting,
  shellPermissionResolutionFor,
} from "./permission-card";

/** Stand in a `window` whose parent is the embedding Imbue Studio chrome, with the
 *  embed endpoint rebound to it, for the duration of `run`. `run` receives a
 *  deliver function that plays a message event into that window. */
function withStubbedEmbedder(parent: object, run: (deliver: (event: unknown) => void) => void): void {
  const listeners: ((event: unknown) => void)[] = [];
  resetEmbedEndpointForTesting();
  vi.stubGlobal("window", {
    parent,
    addEventListener: (type: string, handler: (event: unknown) => void) => {
      if (type === "message") listeners.push(handler);
    },
    removeEventListener: () => undefined,
  });
  try {
    run((event) => {
      for (const listener of [...listeners]) listener(event);
    });
  } finally {
    vi.unstubAllGlobals();
    resetEmbedEndpointForTesting();
  }
}

/** Play one embedder->workspace message into the subscribed cards, through the
 *  real contract endpoint -- so the source and payload checks the shell's
 *  messages pass through are the ones exercised here. */
function deliverFromEmbedder(data: Record<string, unknown>, options: { isFromEmbedder?: boolean } = {}): void {
  vi.spyOn(m, "redraw").mockImplementation(() => undefined);
  const parent = {};
  withStubbedEmbedder(parent, (deliver) => {
    initShellPermissionResolutions();
    deliver({
      // A nested third-party iframe can post here but is not `window.parent`.
      source: options.isFromEmbedder === false ? {} : parent,
      origin: "https://host-ab12.localhost",
      data,
    });
  });
  vi.restoreAllMocks();
}

function makeToolCall(inputChars: number, display?: "permission_request"): ToolCall {
  return {
    tool_call_id: "call-1",
    tool_name: "Bash",
    input_chars: inputChars,
    ...(display ? { display } : {}),
  };
}

function makeResult(output: string, isError = false, permissionRequest?: Record<string, unknown>): ToolResultEvent {
  // Mirror the backend: it parses the untruncated output and attaches the
  // response object as `permission_request` whenever one is present. The card
  // reads ONLY that field now, so the helper attaches it for parseable
  // outputs unless a test passes one explicitly.
  let derived = permissionRequest;
  if (derived === undefined && !isError) {
    const start = output.indexOf("{");
    if (start >= 0) {
      try {
        const parsed: unknown = JSON.parse(output.slice(start));
        if (typeof parsed === "object" && parsed !== null) derived = parsed as Record<string, unknown>;
      } catch {
        derived = undefined;
      }
    }
  }
  return {
    timestamp: "2026-01-01T00:00:00Z",
    type: "tool_result",
    event_id: "evt-result-1",
    source: "session",
    message_uuid: "uuid-1",
    tool_call_id: "call-1",
    tool_name: "Bash",
    output_chars: output.length,
    is_error: isError,
    ...(derived === undefined ? {} : { permission_request: derived }),
  };
}

// Mirror the `PermissionCard` component's pre-render work so each test exercises
// the pure renderer exactly as the live card calls it: parse the request once,
// assemble the raw-request text, and pass in an injected `scopeInfo` (instead of
// driving the async gateway lookup) plus the raw-disclosure state the live
// component owns.
function renderCardFor(
  toolCall: ToolCall,
  toolResult: ToolResultEvent | null,
  resolution: PermissionResolution | null = null,
  scopeInfo: ScopeInfo | null = null,
  rawOpen = false,
  onToggleRaw: () => void = () => {},
): m.Vnode {
  const details = parsePermissionRequest(toolCall, toolResult);
  // The live card assembles rawText from on-demand fetches; these tests drive the pure
  // renderer, so the structured request object (or the open-to-load placeholder) stands in.
  const rawText = toolResult?.permission_request
    ? JSON.stringify(toolResult.permission_request, null, 2)
    : toolResult
      ? "Open to load the raw output\u2026"
      : "";
  return renderPermissionCard(details, scopeInfo, resolution, rawText, toolResult !== null, rawOpen, onToggleRaw);
}

// A realistic input_preview: the command is JSON-encoded and may be truncated
// at 200 chars, but the reserved host appears near the start.
const PERMISSION_INPUT = JSON.stringify({
  command:
    "latchkey curl -XPOST http://latchkey-self.invalid/permission-requests \\\n  -H 'Content-Type: application/json' \\\n  -d '{...}'",
});

// A realistic output: curl writes a progress meter to stderr/stdout before the
// JSON body, so the whole thing is not directly JSON-parseable. The body
// carries the rich fields the card surfaces (rationale, request_type, payload).
const PERMISSION_OUTPUT = `  % Total    % Received % Xferd
100  1007  100   670  100   337
{
  "request_id": "885711ec07bf47239d71294e1534330b",
  "agent_id": "agent-28dc23edadd34caeaba58441ac8e7218",
  "rationale": "I need to read #eng-releases to summarize the deploy thread.",
  "request_type": "predefined",
  "payload": { "scope": "slack-api", "permissions": ["slack-read-all"] }
}`;

// Custom service requests: the payload names a domain, and the endpoint of the
// service's own MCP server when the request signs in to one.
const CUSTOM_KEY_OUTPUT = `{"request_id":"cs-1","rationale":"look up the tasks you asked about","request_type":"custom-service","payload":{"domain":"api.clickup.com","scheme":"https","header":"Authorization: {token}"}}`;
const CUSTOM_MCP_OUTPUT = `{"request_id":"cs-2","rationale":"use Example's own connector","request_type":"custom-service","payload":{"domain":"mcp.example.com","scheme":"https","login":{"url":"https://mcp.example.com/authorize","flow":"mcp","flow_params":{"mcpEndpoint":"https://mcp.example.com/mcp","tokenEndpoint":"https://mcp.example.com/token"}}}}`;

// A file-sharing request: payload carries a path and access mode instead.
const FILE_SHARING_OUTPUT = `{"request_id":"fs-1","rationale":"write the report locally","request_type":"file-sharing","payload":{"path":"/Users/you/Documents/report","access":"WRITE"}}`;

// A workspace request (acting on the user's other Imbue Studio workspaces): payload
// carries verb names and a target workspace, neither of which the card renders
// as details for now -- only the heading and the button.
const WORKSPACE_OUTPUT = `{"request_id":"ws-1","rationale":"export a backup of the old workspace","request_type":"workspace","payload":{"permissions":["minds-workspaces-backups-export"],"target_workspace_id":"agent-a3b7b469ee8341779c9ede1a798c447f"}}`;

// An accounts request (listing the device's signed-in accounts).
const ACCOUNTS_OUTPUT = `{"request_id":"acct-1","rationale":"check which account is signed in","request_type":"accounts","payload":{}}`;

// The backend caps tool output (`_MAX_OUTPUT_LENGTH` in session_parser.py) and
// appends this marker. Mirrored here because the recovery scan's real trigger
// is a response past the backend's preservation ceiling
// (`_MAX_PERMISSION_REQUEST_LENGTH`, 8000): such an event arrives with no
// structured `permission_request` field and only this head-truncated body, so
// these fixtures are exactly what the card sees then.
describe("parsePermissionRequest", () => {
  it("parses the rich details of a successful predefined creation POST", () => {
    const result = parsePermissionRequest(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(PERMISSION_OUTPUT),
    );
    expect(result).toEqual({
      requestId: "885711ec07bf47239d71294e1534330b",
      requestType: "predefined",
      rationale: "I need to read #eng-releases to summarize the deploy thread.",
      scope: "slack-api",
      permissions: ["slack-read-all"],
      path: null,
      access: null,
      domain: null,
      mcpEndpoint: null,
    });
  });

  it("parses a file-sharing request's path and access mode", () => {
    const result = parsePermissionRequest(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(FILE_SHARING_OUTPUT),
    );
    expect(result).toMatchObject({
      requestId: "fs-1",
      requestType: "file-sharing",
      path: "/Users/you/Documents/report",
      access: "WRITE",
      scope: null,
    });
  });

  it("parses a workspace request's id and type", () => {
    const result = parsePermissionRequest(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(WORKSPACE_OUTPUT),
    );
    expect(result).toMatchObject({
      requestId: "ws-1",
      requestType: "workspace",
      rationale: "export a backup of the old workspace",
      scope: null,
      path: null,
    });
  });

  it("ignores tool calls that are not permission-request POSTs", () => {
    const unrelated = makeToolCall(24);
    expect(parsePermissionRequest(unrelated, makeResult("anything"))).toBeNull();
  });

  it("ignores reads of the latchkey permissions endpoints (non-POST host)", () => {
    const read = makeToolCall(72);
    expect(parsePermissionRequest(read, makeResult('{"rules": []}'))).toBeNull();
  });

  it("returns null while the tool result is still pending", () => {
    expect(parsePermissionRequest(makeToolCall(PERMISSION_INPUT.length, "permission_request"), null)).toBeNull();
  });

  it("returns null when the creation call errored", () => {
    const errored = makeResult("request not permitted by the user", true);
    expect(parsePermissionRequest(makeToolCall(PERMISSION_INPUT.length, "permission_request"), errored)).toBeNull();
  });

  it("returns null when the output has no JSON body", () => {
    expect(
      parsePermissionRequest(makeToolCall(PERMISSION_INPUT.length, "permission_request"), makeResult("nope")),
    ).toBeNull();
  });

  it("returns null when the JSON body has no request_id", () => {
    expect(
      parsePermissionRequest(
        makeToolCall(PERMISSION_INPUT.length, "permission_request"),
        makeResult('{"agent_id":"a"}'),
      ),
    ).toBeNull();
  });

  it("prefers the request the backend parsed before it truncated the output", () => {
    // The backend now lifts the response off the untruncated output onto the
    // event. Pair a deliberately unreadable output with that field to prove the
    // field is what's read -- there is nothing in this output to recover from.
    const result = parsePermissionRequest(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult("  % Total    % Received\n{ truncated beyond repai...", false, {
        request_id: "885711ec07bf47239d71294e1534330b",
        rationale: "read the deploy thread",
        request_type: "predefined",
        payload: { scope: "slack-api", permissions: ["slack-read-all"] },
      }),
    );
    expect(result).toEqual({
      requestId: "885711ec07bf47239d71294e1534330b",
      requestType: "predefined",
      rationale: "read the deploy thread",
      scope: "slack-api",
      permissions: ["slack-read-all"],
      path: null,
      access: null,
      domain: null,
      mcpEndpoint: null,
    });
  });
});

// Depth-first search for the first vnode matching a predicate.
function findVnode(
  node: unknown,
  pred: (v: { tag?: unknown }) => boolean,
): { tag?: unknown; children?: unknown } | null {
  if (Array.isArray(node)) {
    for (const child of node) {
      const hit = findVnode(child, pred);
      if (hit) return hit;
    }
    return null;
  }
  if (node !== null && typeof node === "object") {
    const vnode = node as { tag?: unknown; children?: unknown };
    // A closure-component vnode (e.g. m(Button, ...)) carries no markup of its
    // own -- its view runs only when mithril renders it -- so expand it and
    // search what it renders.
    if (typeof vnode.tag === "function") {
      const component = (vnode.tag as (v: unknown) => { view: (v: unknown) => unknown })(vnode);
      return findVnode(component.view(vnode), pred);
    }
    if (pred(vnode)) return vnode;
    return findVnode(vnode.children, pred);
  }
  return null;
}

// The exact text of the first text vnode (tag "#") under a node, or null.
function textOf(node: unknown): string | null {
  const t = findVnode(node, (v) => v.tag === "#" && typeof (v as { children?: unknown }).children === "string");
  return t ? (t.children as string) : null;
}

// The first vnode carrying `className` (exact word match within a possibly
// multi-class attribute), or null.
function findByClass(
  node: unknown,
  className: string,
): { attrs?: Record<string, unknown>; children?: unknown } | null {
  return findVnode(node, (v) => {
    const cls = (v as { attrs?: { className?: unknown } }).attrs?.className;
    return typeof cls === "string" && cls.split(" ").includes(className);
  }) as { attrs?: Record<string, unknown>; children?: unknown } | null;
}

// The solid "Review & respond" button (distinct from the raw-disclosure toggle,
// which is also a <button>): btn--primary is unique to it in this render.
function findReviewButton(node: unknown): { attrs?: Record<string, unknown>; children?: unknown } | null {
  return findByClass(node, "btn--primary");
}

// Every glyph on the card is an `m.trust`ed SVG string, which `findVnode` walks
// straight past, so glyphs are asserted as markup rather than as vnode attrs.
function trustedHtmlIn(node: unknown): string {
  if (Array.isArray(node)) return node.map(trustedHtmlIn).join("");
  if (node !== null && typeof node === "object") {
    const vnode = node as { tag?: unknown; children?: unknown };
    if (vnode.tag === "<" && typeof vnode.children === "string") return vnode.children;
    return trustedHtmlIn(vnode.children);
  }
  return "";
}

// The `src` of the first <img> under a node, or null when there is none.
function markSrc(node: unknown): string | null {
  const image = findVnode(node, (v) => v.tag === "img") as { attrs?: { src?: unknown } } | null;
  return typeof image?.attrs?.src === "string" ? image.attrs.src : null;
}

// Pinned as literals so a card that goes back to a padlock fails here rather
// than at review. (`lock` is gone from the icon set, so this is a regression
// guard for re-adding it, not for a name that still resolves.)
const KEY_PATH = 'd="M2.586 17.414';
const CUBE_PATH = 'd="M21 8a2 2 0 0 0-1-1.73';
const LOCK_RECT = '<rect x="3" y="11"';

// A predefined request naming a service the workspace bundles no artwork for.
const UNBUNDLED_SERVICE_OUTPUT =
  '{"request_id":"x1","request_type":"predefined","rationale":"look something up","payload":{"scope":"madeup-api"}}';

/** A predefined request for `scope`, whose service has a bundled mark. Each
 *  mark-retry test uses its own scope: a mark's failed loads are shared by
 *  every card on the page, so they outlive one test. */
function predefinedRequestOutput(scope: string): string {
  return `{"request_id":"x1","request_type":"predefined","rationale":"look something up","payload":{"scope":"${scope}"}}`;
}

/** Fail the load of the mark `<img>` under `node`, as the browser does: its
 *  error handler runs, if it has one. */
function failMarkLoad(node: unknown): void {
  const image = findVnode(node, (v) => v.tag === "img") as { attrs: { onerror?: () => void } };
  image.attrs.onerror?.();
}

describe("isFiledPermissionRequest", () => {
  // A PreToolUse guard refusing the command is the common way this happens: the
  // harness returns the block message as an errored result and nothing ever
  // reaches the gateway. Rendering that as a permission card sent the user to a
  // Permissions tab with nothing in it.
  const call = makeToolCall(PERMISSION_INPUT.length, "permission_request");

  it("counts a request whose result has not arrived yet", () => {
    expect(isFiledPermissionRequest(call, null)).toBe(true);
  });

  it("counts a request the gateway answered", () => {
    expect(isFiledPermissionRequest(call, makeResult(PERMISSION_OUTPUT))).toBe(true);
  });

  it("does not count a call the harness refused", () => {
    const blocked = makeResult("PreToolUse:Bash hook error: Blocked: file ONE latchkey permission request", true);
    expect(isFiledPermissionRequest(call, blocked)).toBe(false);
  });

  it("does not count a body the gateway rejected", () => {
    // curl exits 0 on a 4xx, so this does not even read as a failed call -- but no
    // request was created, so there is nothing in the Permissions tab to send the
    // user to. Verbatim from a gateway that refused a malformed payload.
    const rejected = makeResult(
      '{\n  "error": "Invalid request body: payload.\'scope\' is required and must be a non-empty string."\n}',
    );
    expect(isFiledPermissionRequest(call, rejected)).toBe(false);
  });

  it("does not count an ordinary tool call", () => {
    expect(isFiledPermissionRequest(makeToolCall(22), null)).toBe(false);
  });
});

describe("renderPermissionCard", () => {
  it("shows the eyebrow, title, rationale, and review button on a pending card", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(PERMISSION_OUTPUT),
    );

    // The eyebrow reads "Permission request"; the title carries the specific
    // subject (the raw scope until the gateway catalog resolves a name).
    expect(textOf(findByClass(vnode, "permission-request-eyebrow"))).toBe("Permission request");
    expect(textOf(findByClass(vnode, "permission-request-title"))).toBe("slack-api");

    // The agent's reason renders directly beneath the title, with no label.
    expect(textOf(findByClass(vnode, "permission-request-reason"))).toBe(
      "I need to read #eng-releases to summarize the deploy thread.",
    );

    // The card no longer lists the specific permissions -- those live in the
    // review modal and the raw disclosure.
    expect(
      findVnode(vnode, (v) => v.tag === "#" && (v as { children?: unknown }).children === "slack-read-all"),
    ).toBeNull();

    const button = findReviewButton(vnode);
    expect(button).not.toBeNull();
    expect(textOf(button)).toBe("Review & respond");
  });

  it("wires the button to open the modal with the request id", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(PERMISSION_OUTPUT),
    );
    const button = findReviewButton(vnode) as { attrs?: { onclick?: (e: Event) => void } } | null;

    resetEmbedEndpointForTesting();
    const postMessage = vi.fn();
    withStubbedEmbedder({ postMessage }, () =>
      button?.attrs?.onclick?.({ preventDefault() {}, stopPropagation() {} } as unknown as Event),
    );
    expect(postMessage).toHaveBeenCalledWith(
      { type: "minds:open-request-modal", requestId: "885711ec07bf47239d71294e1534330b" },
      "*",
    );
  });

  it("shows a pending state with no review button before the result arrives", () => {
    const vnode = renderCardFor(makeToolCall(PERMISSION_INPUT.length, "permission_request"), null);

    expect(textOf(findByClass(vnode, "permission-request-eyebrow"))).toBe("Permission request");
    expect(findReviewButton(vnode)).toBeNull();
    expect(textOf(findByClass(vnode, "permission-request-status"))).toBe("Waiting for the request to register\u2026");
  });

  it("shows a short unreadable status, not a paragraph, when nothing could be recovered", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult('{"agent_id":"a"}'),
    );

    expect(findReviewButton(vnode)).toBeNull();
    expect(textOf(findByClass(vnode, "permission-request-status"))).toBe(
      "Couldn't read this request \u2014 see the Permissions tab.",
    );
    // The toggle is this state's only control, so it must not disappear with
    // the rest of the card.
    expect(findByClass(vnode, "permission-request-raw-toggle")).not.toBeNull();
  });

  it("titles a file-sharing request 'Local files'", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(FILE_SHARING_OUTPUT),
    );
    expect(textOf(findByClass(vnode, "permission-request-title"))).toBe("Local files");
  });

  it("titles an accounts request 'Device accounts'", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(ACCOUNTS_OUTPUT),
    );
    expect(textOf(findByClass(vnode, "permission-request-title"))).toBe("Device accounts");
  });

  it("titles a workspace request 'Other workspaces' with a button and no permission specifics", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(WORKSPACE_OUTPUT),
    );

    expect(textOf(findByClass(vnode, "permission-request-title"))).toBe("Other workspaces");

    // Neither the verb names nor the target workspace id render on the card.
    expect(
      findVnode(
        vnode,
        (v) => v.tag === "#" && (v as { children?: unknown }).children === "minds-workspaces-backups-export",
      ),
    ).toBeNull();
    expect(
      findVnode(
        vnode,
        (v) => v.tag === "#" && (v as { children?: unknown }).children === "agent-a3b7b469ee8341779c9ede1a798c447f",
      ),
    ).toBeNull();

    // The rationale still shows, and the button opens the modal by request id.
    expect(textOf(findByClass(vnode, "permission-request-reason"))).toBe("export a backup of the old workspace");
    const button = findReviewButton(vnode);
    expect(button).not.toBeNull();
    expect(textOf(button)).toBe("Review & respond");
  });

  it("shows an Approved receipt and no review button once granted", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(PERMISSION_OUTPUT),
      "granted",
    );
    expect(
      findVnode(vnode, (v) => v.tag === "#" && (v as { children?: unknown }).children === "Approved"),
    ).not.toBeNull();
    // The compact receipt still names what was requested.
    expect(textOf(findByClass(vnode, "permission-request-receipt-title"))).toBe("slack-api");
    // The action button is replaced by the verdict receipt.
    expect(findReviewButton(vnode)).toBeNull();
  });

  it("shows a Denied receipt once denied", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(PERMISSION_OUTPUT),
      "denied",
    );
    expect(
      findVnode(vnode, (v) => v.tag === "#" && (v as { children?: unknown }).children === "Denied"),
    ).not.toBeNull();
    expect(findReviewButton(vnode)).toBeNull();
  });

  it("shows a couldn't-complete receipt for an error outcome", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(PERMISSION_OUTPUT),
      "error",
    );
    expect(
      findVnode(vnode, (v) => v.tag === "#" && (v as { children?: unknown }).children === "Couldn't complete"),
    ).not.toBeNull();
    expect(findReviewButton(vnode)).toBeNull();
  });

  it("uses the gateway service name as the title once the catalog resolves", () => {
    const scopeInfo: ScopeInfo = {
      scope: "slack-api",
      display_name: "Slack",
      description: "Any interaction with the Slack API.",
      permissions: [{ name: "slack-read-all", description: "All read operations across the Slack API." }],
    };
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(PERMISSION_OUTPUT),
      null,
      scopeInfo,
    );
    expect(textOf(findByClass(vnode, "permission-request-title"))).toBe("Slack");
  });

  it("offers a closed raw disclosure whose toggle reports the click", () => {
    const onToggleRaw = vi.fn();
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(PERMISSION_OUTPUT),
      null,
      null,
      false,
      onToggleRaw,
    );

    const toggle = findByClass(vnode, "permission-request-raw-toggle") as {
      attrs?: { onclick?: (e: Event) => void };
    } | null;
    expect(toggle).not.toBeNull();
    expect(textOf(toggle)).toBe("Show raw request");
    // Closed: the raw pre isn't rendered.
    expect(findVnode(vnode, (v) => v.tag === "pre")).toBeNull();

    toggle?.attrs?.onclick?.({ preventDefault() {}, stopPropagation() {} } as unknown as Event);
    expect(onToggleRaw).toHaveBeenCalledTimes(1);
  });

  it("renders the raw request text and a 'Hide' toggle when the disclosure is open", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(PERMISSION_OUTPUT),
      null,
      null,
      true,
    );

    expect(textOf(findByClass(vnode, "permission-request-raw-toggle"))).toBe("Hide raw request");
    const raw = findByClass(vnode, "permission-request-raw");
    expect(raw).not.toBeNull();
    const rawTextNode = findVnode(
      raw,
      (v) => v.tag === "#" && typeof (v as { children?: unknown }).children === "string",
    );
    expect(rawTextNode?.children as string).toContain('"request_id": "885711ec07bf47239d71294e1534330b"');
  });

  it("keeps the raw disclosure available on a resolved card", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(PERMISSION_OUTPUT),
      "granted",
      null,
      true,
    );
    expect(textOf(findByClass(vnode, "permission-request-raw-toggle"))).toBe("Hide raw request");
    expect(findByClass(vnode, "permission-request-raw")).not.toBeNull();
  });

  it("heads every card state with a key, and never brings the lock back", () => {
    const states: [string, m.Vnode][] = [
      [
        "pending",
        renderCardFor(makeToolCall(PERMISSION_INPUT.length, "permission_request"), makeResult(PERMISSION_OUTPUT)),
      ],
      [
        "resolved",
        renderCardFor(
          makeToolCall(PERMISSION_INPUT.length, "permission_request"),
          makeResult(PERMISSION_OUTPUT),
          "granted",
        ),
      ],
      [
        "unreadable",
        renderCardFor(makeToolCall(PERMISSION_INPUT.length, "permission_request"), makeResult('{"agent_id":"a"}')),
      ],
    ];
    for (const [state, vnode] of states) {
      expect(trustedHtmlIn(findByClass(vnode, "permission-request-eyebrow")), state).toContain(KEY_PATH);
      expect(trustedHtmlIn(vnode), state).not.toContain(LOCK_RECT);
    }
  });

  it("badges a service request with that service's own mark", () => {
    const badge = findByClass(
      renderCardFor(makeToolCall(PERMISSION_INPUT.length, "permission_request"), makeResult(PERMISSION_OUTPUT)),
      "permission-request-badge",
    );
    expect(markSrc(badge)).toContain("slack");
    // The mark replaces the glyph rather than sitting beside it.
    expect(trustedHtmlIn(badge)).toBe("");
  });

  it("badges a request that names no app with the cube", () => {
    // A file-sharing request is about local files; there is no app to show.
    const badge = findByClass(
      renderCardFor(makeToolCall(PERMISSION_INPUT.length, "permission_request"), makeResult(FILE_SHARING_OUTPUT)),
      "permission-request-badge",
    );
    expect(trustedHtmlIn(badge)).toContain(CUBE_PATH);
    expect(markSrc(badge)).toBeNull();
  });

  it("badges a service we ship no mark for with the cube", () => {
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult(UNBUNDLED_SERVICE_OUTPUT),
    );
    const badge = findByClass(vnode, "permission-request-badge");
    expect(trustedHtmlIn(badge)).toContain(CUBE_PATH);
    expect(markSrc(badge)).toBeNull();
    // The card still names the service, so the cube reads as the artwork's
    // absence and not as a card that failed to read the request.
    expect(textOf(findByClass(vnode, "permission-request-title"))).toBe("madeup-api");
  });

  it("keeps the service mark on the resolved receipt", () => {
    const badge = findByClass(
      renderCardFor(
        makeToolCall(PERMISSION_INPUT.length, "permission_request"),
        makeResult(PERMISSION_OUTPUT),
        "granted",
      ),
      "permission-request-badge--sm",
    );
    expect(markSrc(badge)).toContain("slack");
  });

  describe("when the mark fails to load", () => {
    beforeEach(() => {
      vi.useFakeTimers();
      vi.spyOn(m, "redraw").mockImplementation(() => undefined);
    });

    afterEach(() => {
      vi.useRealTimers();
      vi.restoreAllMocks();
    });

    /** The mark URLs the badges of `cardsShowingMark` cards for `scope` load,
     *  in order, until a failed load leaves the badge on the cube for good.
     *  Every card reports each failure, as every card's `<img>` would. */
    function markLoadsUntilCube(scope: string, cardsShowingMark: number): string[] {
      const toolCall = makeToolCall(PERMISSION_INPUT.length, "permission_request");
      const result = makeResult(predefinedRequestOutput(scope));
      const badge = (): unknown => findByClass(renderCardFor(toolCall, result), "permission-request-badge");
      const loads: string[] = [];
      for (let src = markSrc(badge()); src !== null; src = markSrc(badge())) {
        loads.push(src);
        expect(loads.length, "the retries never run out").toBeLessThan(10);
        const failingBadges = Array.from({ length: cardsShowingMark }, badge);
        for (const failing of failingBadges) failMarkLoad(failing);
        // While a retry waits, the badge shows the cube rather than a broken image.
        expect(trustedHtmlIn(badge())).toContain(CUBE_PATH);
        vi.runOnlyPendingTimers();
      }
      expect(trustedHtmlIn(badge())).toContain(CUBE_PATH);
      return loads;
    }

    it("fetches it again, then settles on the cube once the retries run out", () => {
      const loads = markLoadsUntilCube("linear-api", 1);

      expect(loads[0]).toContain("linear");
      expect(loads.length).toBeGreaterThan(1);
      // Each retry is the same mark under a query the browser has not seen fail.
      loads.slice(1).forEach((src, index) => {
        expect(src.startsWith(loads[0])).toBe(true);
        expect(new URL(src, "http://chat.invalid").searchParams.get("retry")).toBe(String(index + 1));
      });
      vi.runAllTimers();
      expect(
        markSrc(
          renderCardFor(
            makeToolCall(PERMISSION_INPUT.length, "permission_request"),
            makeResult(predefinedRequestOutput("linear-api")),
          ),
        ),
      ).toBeNull();
    });

    it("counts one failed load once however many cards show the mark", () => {
      const singleCardLoads = markLoadsUntilCube("github-rest-api", 1).length;
      expect(markLoadsUntilCube("notion-mcp-api", 3)).toHaveLength(singleCardLoads);
    });
  });

  it("badges a receipt whose request could not be parsed with the cube", () => {
    // The receipt renders before the unreadable-request branch, so `details` is
    // null there and the badge must still have something to draw.
    const vnode = renderCardFor(
      makeToolCall(PERMISSION_INPUT.length, "permission_request"),
      makeResult('{"agent_id":"a"}'),
      "granted",
    );
    const badge = findByClass(vnode, "permission-request-badge--sm");
    expect(trustedHtmlIn(badge)).toContain(CUBE_PATH);
    expect(textOf(findByClass(vnode, "permission-request-receipt-title"))).toBe("Permission request");
  });
});

const CLICK = { preventDefault() {}, stopPropagation() {} } as unknown as Event;

const SLACK_OFFER: CloudConnectionsOffer = {
  is_offered: true,
  provider_name: "Anthropic",
  connector_name: "Slack",
  account_name: "Claude",
  connector_names: ["Slack", "Gmail", "Google Drive", "Notion"],
  is_restart_only: false,
};
const NO_OFFER: CloudConnectionsOffer = {
  is_offered: false,
  provider_name: null,
  connector_name: null,
  account_name: null,
  connector_names: [],
  is_restart_only: false,
};
const SLACK_REQUEST_ID = "885711ec07bf47239d71294e1534330b";

/** Every text under a node, run together: an option's description is text broken by an <em>. */
function allText(node: unknown): string {
  if (typeof node === "string") return node;
  if (Array.isArray(node)) return node.map(allText).join("");
  if (node !== null && typeof node === "object") {
    const vnode = node as { tag?: unknown; children?: unknown };
    if (typeof vnode.tag === "function") {
      const component = (vnode.tag as (v: unknown) => { view: (v: unknown) => unknown })(vnode);
      return allText(component.view(vnode));
    }
    return allText(vnode.children);
  }
  return "";
}

describe("the cloud-connections offer on the card", () => {
  const card = PermissionCard();
  const dialog = CloudConnectionsDialog();
  const cardFor = (chatId: string, output: string = PERMISSION_OUTPUT): m.Vnode =>
    card.view({
      attrs: {
        toolCall: makeToolCall(PERMISSION_INPUT.length, "permission_request"),
        toolResult: makeResult(output),
        resolution: null,
        chatId,
        assistantEventId: "evt-1",
      },
    } as unknown as Parameters<typeof card.view>[0]) as m.Vnode;
  const dialogFor = (chatId: string): unknown =>
    dialog.view({ attrs: { chatId } } as unknown as Parameters<typeof dialog.view>[0]);
  const review = (vnode: m.Vnode): void => (findReviewButton(vnode)?.attrs?.onclick as (e: Event) => void)(CLICK);
  const choose = (chatId: string, choice: "studio" | "cloud"): void =>
    (
      findByClass(findByClass(dialogFor(chatId), `cloud-connections-option--${choice}`), "cloud-connections-radio")
        ?.attrs?.onchange as () => void
    )();
  const pressContinue = (chatId: string): void =>
    (findByClass(dialogFor(chatId), "cloud-connections-continue")?.attrs?.onclick as () => void)();

  beforeEach(() => {
    resetCloudConnectionsOffersForTesting();
    resetCloudConnectionsDialogForTesting();
    vi.spyOn(m, "redraw").mockImplementation(() => undefined);
  });

  afterEach(() => {
    resetCloudConnectionsOffersForTesting();
    resetCloudConnectionsDialogForTesting();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("asks about a custom service by its domain, and by its MCP server when the request connects one", () => {
    const toolCall = makeToolCall(PERMISSION_INPUT.length, "permission_request");
    const byKey = parsePermissionRequest(toolCall, makeResult(CUSTOM_KEY_OUTPUT));
    const byServer = parsePermissionRequest(toolCall, makeResult(CUSTOM_MCP_OUTPUT));
    const forService = parsePermissionRequest(toolCall, makeResult(PERMISSION_OUTPUT));
    const forFiles = parsePermissionRequest(toolCall, makeResult(FILE_SHARING_OUTPUT));

    expect(requestedServiceOf(byKey)).toEqual({ domain: "api.clickup.com", mcpEndpoint: null });
    expect(requestedServiceOf(byServer)).toEqual({
      domain: "mcp.example.com",
      mcpEndpoint: "https://mcp.example.com/mcp",
    });
    expect(requestedServiceOf(forService)).toEqual({ scope: "slack-api" });
    expect(requestedServiceOf(forFiles)).toBeNull();
    expect(requestedServiceOf(null)).toBeNull();
  });

  it("adds nothing to the card: the review button is the only one, and without an offer it opens the modal", () => {
    seedCloudConnectionsOffer("chat-1", { scope: "slack-api" }, SLACK_OFFER);
    seedCloudConnectionsOffer("chat-2", { scope: "slack-api" }, NO_OFFER);
    const postMessage = vi.fn();

    expect(textOf(findReviewButton(cardFor("chat-1")))).toBe("Review & respond");
    withStubbedEmbedder({ postMessage }, () => review(cardFor("chat-2")));

    expect(postMessage).toHaveBeenCalledWith({ type: "minds:open-request-modal", requestId: SLACK_REQUEST_ID }, "*");
    expect(isCloudConnectionsDialogOpen("chat-2")).toBe(false);
    expect(dialogFor("chat-2")).toBeNull();
  });

  it("opens the dialog ahead of the review when the account has a connection for the service", () => {
    seedCloudConnectionsOffer("chat-1", { scope: "slack-api" }, SLACK_OFFER);
    const postMessage = vi.fn();

    withStubbedEmbedder({ postMessage }, () => review(cardFor("chat-1")));

    // The request's own modal waits for the answer.
    expect(postMessage).not.toHaveBeenCalled();
    expect(isCloudConnectionsDialogOpen("chat-1")).toBe(true);
    // Another chat's panel does not draw it.
    expect(dialogFor("chat-2")).toBeNull();
    const shown = dialogFor("chat-1");
    expect(textOf(findByClass(shown, "modal-title"))).toBe("Use your Claude connectors?");
    expect(textOf(findByClass(shown, "cloud-connections-summary"))).toBe(
      "Your Claude account already connects to Slack, Gmail, Google Drive, and Notion. Do you want to use them?",
    );
    const studio = findByClass(shown, "cloud-connections-option--studio");
    const cloud = findByClass(shown, "cloud-connections-option--cloud");
    expect(textOf(findByClass(studio, "cloud-connections-option-title"))).toBe("Re-connect through Studio");
    expect(textOf(findByClass(studio, "cloud-connections-recommended"))).toBe("Recommended");
    expect(allText(findByClass(studio, "cloud-connections-option-description"))).toBe(
      "Studio provides fine-grained control over what agents and apps can see or do. You will have to " +
        "re-authorize these services.",
    );
    expect(textOf(findByClass(cloud, "cloud-connections-option-title"))).toBe("Use existing Claude connectors");
    expect(findByClass(cloud, "cloud-connections-recommended")).toBeNull();
    expect(allText(findByClass(cloud, "cloud-connections-option-description"))).toBe(
      "Quick to start, but less secure. Agents will have all of the access you gave Claude. " +
        "Studio can't limit or review it.",
    );
    // The recommended option is chosen to begin with, so Continue is ready at once.
    expect(findByClass(studio, "cloud-connections-radio")?.attrs?.checked).toBe(true);
    expect(findByClass(cloud, "cloud-connections-radio")?.attrs?.checked).toBe(false);
    expect(findByClass(shown, "cloud-connections-continue")?.attrs?.disabled).toBe(false);
    expect(textOf(findByClass(shown, "cloud-connections-note"))).toBe("You can change this later in Settings.");
  });

  it("is drawn for a custom service request, in the words of the account it is on", () => {
    seedCloudConnectionsOffer(
      "chat-1",
      { domain: "api.clickup.com", mcpEndpoint: null },
      {
        ...SLACK_OFFER,
        provider_name: "OpenAI",
        account_name: "ChatGPT",
        connector_name: "ClickUp",
        connector_names: ["ClickUp"],
      },
    );

    review(cardFor("chat-1", CUSTOM_KEY_OUTPUT));

    const shown = dialogFor("chat-1");
    expect(textOf(findByClass(shown, "modal-title"))).toBe("Use your ChatGPT connectors?");
    expect(textOf(findByClass(shown, "cloud-connections-summary"))).toBe(
      "Your ChatGPT account already connects to ClickUp. Do you want to use it?",
    );
  });

  it("names the first few connectors and counts the rest", () => {
    const names = ["Slack", "Gmail", "Google Drive", "Notion", "Linear", "Asana"];
    expect(connectorSummary({ ...SLACK_OFFER, connector_names: names })).toBe(
      "Your Claude account already connects to Slack, Gmail, Google Drive, Notion, and 2 more. Do you want to use them?",
    );
    expect(connectorSummary({ ...SLACK_OFFER, connector_names: ["Slack", "Gmail"] })).toBe(
      "Your Claude account already connects to Slack and Gmail. Do you want to use them?",
    );
  });

  it("goes on to the request's review and ends the offer when the user keeps to Studio", async () => {
    seedCloudConnectionsOffer("chat-1", { scope: "slack-api" }, SLACK_OFFER);
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ choice: "STUDIO" }) }));
    vi.stubGlobal("fetch", fetchMock);
    const postMessage = vi.fn();
    review(cardFor("chat-1"));

    // Studio is already chosen: Continue alone keeps to it.
    withStubbedEmbedder({ postMessage }, () => pressContinue("chat-1"));
    await Promise.resolve();

    expect(fetchMock).toHaveBeenCalledWith("/api/chats/chat-1/cloud-connections/decline", { method: "POST" });
    expect(postMessage).toHaveBeenCalledWith({ type: "minds:open-request-modal", requestId: SLACK_REQUEST_ID }, "*");
    expect(dialogFor("chat-1")).toBeNull();
    // The request is still pending, and the next press of its button goes straight to the review.
    const after = cardFor("chat-1");
    expect(findByClass(after, "permission-request-verdict")).toBeNull();
    withStubbedEmbedder({ postMessage }, () => review(after));
    expect(postMessage).toHaveBeenCalledTimes(2);
    expect(isCloudConnectionsDialogOpen("chat-1")).toBe(false);
  });

  it("turns the connectors on when the user chooses them, waiting out the chat's restart", async () => {
    seedCloudConnectionsOffer("chat-1", { scope: "slack-api" }, SLACK_OFFER);
    let finish: (response: unknown) => void = () => undefined;
    const fetchMock = vi.fn(() => new Promise((resolve) => (finish = resolve)));
    vi.stubGlobal("fetch", fetchMock);
    const postMessage = vi.fn();
    review(cardFor("chat-1"));

    choose("chat-1", "cloud");
    withStubbedEmbedder({ postMessage }, () => pressContinue("chat-1"));

    expect(fetchMock).toHaveBeenCalledWith("/api/chats/chat-1/cloud-connections/enable", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ request_id: SLACK_REQUEST_ID }),
    });
    const busy = findByClass(dialogFor("chat-1"), "cloud-connections-continue");
    expect(textOf(busy)).toBe("Restarting the chat…");
    expect(busy?.attrs?.disabled).toBe(true);

    finish({ ok: true, status: 200, json: async () => ({}) });
    await vi.waitFor(() => expect(dialogFor("chat-1")).toBeNull());

    // The request's own review never opened, and its card says what happened instead.
    expect(postMessage).not.toHaveBeenCalled();
    const taken = cardFor("chat-1");
    expect(textOf(findByClass(taken, "permission-request-verdict"))).toBe("Cloud connections enabled instead");
    expect(findByClass(taken, "permission-request-verdict--cloud_connections")).not.toBeNull();
    expect(findReviewButton(taken)).toBeNull();
  });

  it("asks nothing in a chat that only has to restart, and offers the restart beside the review", async () => {
    seedCloudConnectionsOffer("chat-1", { scope: "slack-api" }, { ...SLACK_OFFER, is_restart_only: true });
    const postMessage = vi.fn();

    // The workspace has already answered, so the review button goes straight to the request's review.
    withStubbedEmbedder({ postMessage }, () => review(cardFor("chat-1")));
    expect(postMessage).toHaveBeenCalledWith({ type: "minds:open-request-modal", requestId: SLACK_REQUEST_ID }, "*");
    expect(isCloudConnectionsDialogOpen("chat-1")).toBe(false);

    // Stubbed only now: the embedder stand-in above clears every stubbed global as it leaves.
    let finish: (response: unknown) => void = () => undefined;
    const fetchMock = vi.fn(() => new Promise((resolve) => (finish = resolve)));
    vi.stubGlobal("fetch", fetchMock);

    const pending = cardFor("chat-1");
    const restart = findByClass(pending, "permission-request-restart");
    expect(textOf(restart)).toBe("Restart chat to use Claude connectors");
    expect(String(restart?.attrs?.className).split(" ")).toContain("btn--secondary");
    expect(findByClass(findByClass(pending, "permission-request-choices"), "btn--primary")).not.toBeNull();

    (restart?.attrs?.onclick as (e: Event) => void)(CLICK);

    expect(fetchMock).toHaveBeenCalledWith("/api/chats/chat-1/cloud-connections/enable", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ request_id: SLACK_REQUEST_ID }),
    });
    const busy = findByClass(cardFor("chat-1"), "permission-request-restart");
    expect(textOf(busy)).toBe("Restarting the chat\u2026");
    expect(busy?.attrs?.disabled).toBe(true);

    finish({ ok: true, status: 200, json: async () => ({}) });
    await vi.waitFor(() =>
      expect(textOf(findByClass(cardFor("chat-1"), "permission-request-verdict"))).toBe(
        "Cloud connections enabled instead",
      ),
    );
    expect(findByClass(cardFor("chat-1"), "permission-request-restart")).toBeNull();
  });

  it("says why on the card when the restart for the connectors failed", async () => {
    seedCloudConnectionsOffer("chat-1", { scope: "slack-api" }, { ...SLACK_OFFER, is_restart_only: true });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: false, status: 500, json: async () => ({ detail: "The agent would not start." }) })),
    );

    (findByClass(cardFor("chat-1"), "permission-request-restart")?.attrs?.onclick as (e: Event) => void)(CLICK);

    await vi.waitFor(() =>
      expect(textOf(findByClass(cardFor("chat-1"), "permission-request-restart-error"))).toBe(
        "The agent would not start.",
      ),
    );
    expect(textOf(findByClass(cardFor("chat-1"), "permission-request-restart"))).toBe(
      "Restart chat to use Claude connectors",
    );
  });

  it("has no restart button on a card whose chat is asked the question, or is offered nothing", () => {
    seedCloudConnectionsOffer("chat-1", { scope: "slack-api" }, SLACK_OFFER);
    seedCloudConnectionsOffer("chat-2", { scope: "slack-api" }, NO_OFFER);

    expect(findByClass(cardFor("chat-1"), "permission-request-restart")).toBeNull();
    expect(findByClass(cardFor("chat-2"), "permission-request-restart")).toBeNull();
  });

  it("stays open and says why when the connectors could not be turned on", async () => {
    seedCloudConnectionsOffer("chat-1", { scope: "slack-api" }, SLACK_OFFER);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: false, status: 500, json: async () => ({ detail: "The agent would not start." }) })),
    );
    review(cardFor("chat-1"));
    choose("chat-1", "cloud");

    pressContinue("chat-1");

    await vi.waitFor(() =>
      expect(textOf(findByClass(dialogFor("chat-1"), "cloud-connections-error"))).toBe("The agent would not start."),
    );
    expect(textOf(findByClass(dialogFor("chat-1"), "cloud-connections-continue"))).toBe("Continue");
    expect(findReviewButton(cardFor("chat-1"))).not.toBeNull();
  });
});

describe("openPermissionRequest", () => {
  it("posts the open-request-modal message to the parent window", () => {
    // The chat UI runs inside an iframe; vitest's node environment has no
    // `window`, so stand one in with a spy parent. The embed endpoint binds to
    // whatever window exists on first use, so reset it around the stub.
    const postMessage = vi.fn();
    withStubbedEmbedder({ postMessage }, () => openPermissionRequest("req-123"));
    expect(postMessage).toHaveBeenCalledWith({ type: "minds:open-request-modal", requestId: "req-123" }, "*");
  });
});

// -- Shell-reported verdicts ---------------------------------------------------

describe("shell-reported verdicts", () => {
  beforeEach(() => {
    resetShellPermissionResolutionsForTesting();
    vi.spyOn(m, "redraw").mockImplementation(() => undefined);
  });

  afterEach(() => {
    resetShellPermissionResolutionsForTesting();
    vi.restoreAllMocks();
  });

  it("records the verdicts a resolutions message carries and redraws", () => {
    notePermissionResolutions({
      type: "minds:permission-resolutions",
      resolutions: [
        { requestId: "req-a", resolution: "denied" },
        { requestId: "req-b", resolution: "granted" },
        { requestId: "req-c", resolution: "maybe" },
        { requestId: "", resolution: "granted" },
      ],
    });
    expect(shellPermissionResolutionFor("req-a")).toBe("denied");
    expect(shellPermissionResolutionFor("req-b")).toBe("granted");
    // Off-shape entries are dropped without poisoning the rest.
    expect(shellPermissionResolutionFor("req-c")).toBeNull();
    expect(m.redraw).toHaveBeenCalled();
  });

  it("flips the live card once the shell reports its verdict", () => {
    // The shell reported this request granted -- as the live one-entry push or
    // the page-load snapshot; the transcript walk hasn't classified a
    // resolution yet (`resolution: null`), but the card should already render
    // the Approved receipt.
    notePermissionResolutions({
      type: "minds:permission-resolutions",
      resolutions: [{ requestId: "fs-1", resolution: "granted" }],
    });
    const card = PermissionCard();
    const vnode = card.view({
      attrs: {
        toolCall: makeToolCall(PERMISSION_INPUT.length, "permission_request"),
        toolResult: makeResult(FILE_SHARING_OUTPUT),
        resolution: null,
      },
    } as unknown as Parameters<typeof card.view>[0]);
    const verdict = findByClass(vnode, "permission-request-verdict");
    expect(verdict).not.toBeNull();
    expect(textOf(verdict)).toBe("Approved");
    expect(findReviewButton(vnode)).toBeNull();
  });
});

// Delivery through the real endpoint needs the contract snapshot to know
// PERMISSION_RESOLUTIONS (a stale snapshot's validator drops the type before
// any handler runs; this repo deliberately does not edit system/vendor by
// hand). These un-skip themselves once a newer mngr carries it, and cover
// the source and payload checks the shell's messages actually pass through.
const HAS_RESOLUTIONS_MESSAGE = "PERMISSION_RESOLUTIONS" in embedContract;

describe.skipIf(!HAS_RESOLUTIONS_MESSAGE)("shell resolutions via the contract", () => {
  beforeEach(() => {
    resetShellPermissionResolutionsForTesting();
  });

  afterEach(() => {
    resetShellPermissionResolutionsForTesting();
  });

  it("records verdicts from this page's embedder, and only from it", () => {
    deliverFromEmbedder({
      type: "minds:permission-resolutions",
      resolutions: [{ requestId: "req-hydrated", resolution: "granted" }],
    });
    deliverFromEmbedder(
      {
        type: "minds:permission-resolutions",
        resolutions: [{ requestId: "req-forged", resolution: "granted" }],
      },
      { isFromEmbedder: false },
    );
    // The contract validator rejects the whole message on one off-shape entry.
    deliverFromEmbedder({
      type: "minds:permission-resolutions",
      resolutions: [{ requestId: "req-rejected", resolution: "error" }],
    });
    expect(shellPermissionResolutionFor("req-hydrated")).toBe("granted");
    expect(shellPermissionResolutionFor("req-forged")).toBeNull();
    expect(shellPermissionResolutionFor("req-rejected")).toBeNull();
  });
});
