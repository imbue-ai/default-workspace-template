/** Stands in for the browser's ``EventSource`` in tests, its events fired by hand. */
export class FakeEventSource {
  static instances: FakeEventSource[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  isClosed = false;
  private readonly listenersByName = new Map<string, () => void>();

  constructor(readonly url: string) {
    FakeEventSource.instances.push(this);
  }

  static latest(): FakeEventSource {
    const latest: FakeEventSource | undefined = FakeEventSource.instances[FakeEventSource.instances.length - 1];
    if (latest === undefined) throw new Error("no event stream was opened");
    return latest;
  }

  addEventListener(name: string, listener: () => void): void {
    this.listenersByName.set(name, listener);
  }

  removeEventListener(name: string, listener: () => void): void {
    if (this.listenersByName.get(name) === listener) this.listenersByName.delete(name);
  }

  fireNamed(name: string): void {
    this.listenersByName.get(name)?.();
  }

  close(): void {
    this.isClosed = true;
  }
}

/** Show or hide the page, as the browser reports it. */
export function setPageVisible(isVisible: boolean): void {
  Object.defineProperty(document, "visibilityState", {
    value: isVisible ? "visible" : "hidden",
    configurable: true,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}
