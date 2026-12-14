/** neko's WebSocket, reached through the service's ``/neko/`` proxy with the session token: ``{event, payload}``
 *  messages both ways (docs/system/specs/screen/spec.md section 2.3). */

export type NekoEventHandler = (payload: Record<string, unknown>) => void;

const RECONNECT_MS = 1500;

export class NekoSocket {
  private socket: WebSocket | null = null;
  private readonly handlers = new Map<string, NekoEventHandler[]>();
  private timer = 0;
  private isClosed = false;

  constructor(
    private readonly token: string,
    private readonly onOpen: () => void,
    /** Every close, a stop's included: the socket reopens by itself after one that was not a stop. */
    private readonly onClose: () => void = () => undefined,
  ) {}

  on(event: string, handler: NekoEventHandler): void {
    const list = this.handlers.get(event) ?? [];
    list.push(handler);
    this.handlers.set(event, list);
  }

  send(event: string, payload?: unknown): void {
    if (this.socket === null || this.socket.readyState !== WebSocket.OPEN) return;
    this.socket.send(JSON.stringify(payload === undefined ? { event } : { event, payload }));
  }

  get isOpen(): boolean {
    return this.socket !== null && this.socket.readyState === WebSocket.OPEN;
  }

  start(): void {
    this.open();
  }

  stop(): void {
    this.isClosed = true;
    window.clearTimeout(this.timer);
    this.socket?.close();
    this.socket = null;
  }

  /** Reopen now rather than after the close of a socket the browser let die (a phone's return from the background,
   *  where the close lands late and the reopen a moment after it). A socket still being opened is left to finish;
   *  nothing happens after a stop. */
  reconnectNow(): void {
    if (this.isClosed) return;
    const stale = this.socket;
    if (stale !== null && stale.readyState === WebSocket.CONNECTING) return;
    window.clearTimeout(this.timer);
    if (stale !== null) {
      // Its close, whenever it lands, must not schedule a second reopen.
      stale.onclose = null;
      stale.onmessage = null;
      // A close the browser already reported has been passed on; only one still to come is reported here.
      const isCloseUnreported = stale.readyState !== WebSocket.CLOSED;
      stale.close();
      this.socket = null;
      if (isCloseUnreported) this.onClose();
    }
    this.open();
  }

  private open(): void {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(
      `${protocol}//${window.location.host}/neko/api/ws?token=${encodeURIComponent(this.token)}`,
    );
    this.socket = socket;
    socket.onopen = () => this.onOpen();
    socket.onmessage = (message) => {
      let parsed: { event?: unknown; payload?: unknown };
      try {
        parsed = JSON.parse(String(message.data)) as { event?: unknown; payload?: unknown };
      } catch (error) {
        console.warn("[screen] unreadable neko message", error);
        return;
      }
      if (typeof parsed.event !== "string") return;
      if (parsed.event === "system/heartbeat") this.send("client/heartbeat");
      const payload = (parsed.payload ?? {}) as Record<string, unknown>;
      for (const handler of this.handlers.get(parsed.event) ?? []) handler(payload);
    };
    socket.onclose = () => {
      this.onClose();
      if (this.isClosed) return;
      this.timer = window.setTimeout(() => this.open(), RECONNECT_MS);
    };
  }
}
