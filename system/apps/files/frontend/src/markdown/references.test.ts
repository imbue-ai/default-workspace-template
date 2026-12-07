import { describe, expect, it } from "vitest";

import { referenceOf } from "./references";

const ORIGIN = "http://files.localhost:8300";
const FILE = "/home/user/workspace/notes/plan.md";

function of(address: string) {
  return referenceOf(address, FILE, ORIGIN);
}

function path(path: string, fragment = "") {
  return { kind: "path", path, fragment };
}

describe("where a markdown file's link or picture leads", () => {
  it("reads a relative address from the file's own folder", () => {
    expect(of("other.md")).toEqual(path("/home/user/workspace/notes/other.md"));
    expect(of("./charts/q4.png")).toEqual(path("/home/user/workspace/notes/charts/q4.png"));
    expect(of("../README.md#setup")).toEqual(path("/home/user/workspace/README.md", "setup"));
    expect(of("my%20notes.md")).toEqual(path("/home/user/workspace/notes/my notes.md"));
    expect(of("archive/")).toEqual(path("/home/user/workspace/notes/archive/"));
    expect(of("other.md?raw=1")).toEqual(path("/home/user/workspace/notes/other.md"));
  });

  it("reads an absolute path, a file: URL of this machine, and an address on the page's origin as a path", () => {
    expect(of("/home/user/workspace/data/q4.png")).toEqual(path("/home/user/workspace/data/q4.png"));
    expect(of("file:///home/user/workspace/data/q4.png")).toEqual(path("/home/user/workspace/data/q4.png"));
    expect(of("file://localhost/home/user/a.md")).toEqual(path("/home/user/a.md"));
    expect(of(`${ORIGIN}/home/user/a.md`)).toEqual(path("/home/user/a.md"));
  });

  it("reads a file shared live from a computer from that computer's folder", () => {
    expect(referenceOf("chart.png", "/__remote/mac-1/Users/kim/report.md", ORIGIN)).toEqual(
      path("/__remote/mac-1/Users/kim/chart.png"),
    );
  });

  it("leads nowhere for a file: URL of another machine, or for Files' own routes", () => {
    expect(of("file://elsewhere/home/user/a.md")).toEqual({ kind: "none" });
    expect(of("/__files/api/connections")).toEqual({ kind: "none" });
    expect(of("/__files")).toEqual({ kind: "none" });
    expect(of("/x/%2E%2E/__files/assets/a.png")).toEqual({ kind: "none" });
  });

  it("leads nowhere for a path that would name another place once written back into an address", () => {
    for (const address of [
      "/%2Fother-host.example/one.png",
      "file://localhost//other-host.example/two.png",
      "file:///%2Fother-host.example/three.png",
      "/photos/..%2F__files/assets/four.png",
      "/home//user/a.png",
      "/home/user/%2E/a.png%2F",
      "/home/user/a%00.png",
      "/home/user/%E0%A4%A.png",
    ]) {
      expect(of(address), address).toEqual({ kind: "none" });
    }
    expect(of("/")).toEqual(path("/"));
  });

  it("reads no blob: address as a path on the page's origin", () => {
    expect(of(`blob:${ORIGIN}/0f8b2c1e-0000-4000-8000-000000000000`)).toEqual({ kind: "none" });
  });

  it("leads elsewhere for the web, mail, a phone, and another app's scheme", () => {
    for (const url of [
      "https://example.com/a?b#c",
      "mailto:kim@example.com",
      "tel:+15550100",
      "slack://open?team=T1",
    ]) {
      expect(of(url)).toEqual({ kind: "elsewhere", url });
    }
  });

  it("leads nowhere for what runs script, carries its own content, or names a file and line", () => {
    for (const address of ["javascript:alert(1)", "vbscript:x", "data:text/html,hi", "blob:null/1", "q4.md:12"]) {
      expect(of(address)).toEqual({ kind: "none" });
    }
    expect(of("http://[::1")).toEqual({ kind: "none" });
  });
});
