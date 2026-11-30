import { describe, expect, it } from "vitest";

import { failureReasonOf, readFrameMessage } from "./protocol";

describe("what the PDF frame may ask of the page", () => {
  it("takes a range of whole bytes from the start of the file onwards", () => {
    expect(readFrameMessage({ type: "range", begin: 0, end: 65536 })).toEqual({ type: "range", begin: 0, end: 65536 });
    expect(readFrameMessage({ type: "range", begin: 1.5, end: 4 })).toBeNull();
    expect(readFrameMessage({ type: "range", begin: -1, end: 4 })).toBeNull();
    expect(readFrameMessage({ type: "range", begin: 4, end: 4 })).toBeNull();
    expect(readFrameMessage({ type: "range", begin: "0", end: 4 })).toBeNull();
  });

  it("takes a request for one of PDF.js's own files by a plain name of the right kind", () => {
    expect(readFrameMessage({ type: "asset", id: 3, kind: "cMapUrl", filename: "UniJIS-UCS2-H.bcmap" })).toEqual({
      type: "asset",
      id: 3,
      kind: "cMapUrl",
      filename: "UniJIS-UCS2-H.bcmap",
    });
    expect(
      readFrameMessage({ type: "asset", id: 1, kind: "standardFontDataUrl", filename: "FoxitSerif.pfb" }),
    ).not.toBeNull();
    expect(readFrameMessage({ type: "asset", id: 1, kind: "wasmUrl", filename: "openjpeg.wasm" })).not.toBeNull();
  });

  it("refuses an asset name that could reach anything else", () => {
    const asking = (kind: string, filename: string) => readFrameMessage({ type: "asset", id: 1, kind, filename });
    expect(asking("cMapUrl", "../../../home/user/secret.bcmap")).toBeNull();
    expect(asking("cMapUrl", "a/b.bcmap")).toBeNull();
    expect(asking("cMapUrl", "UniJIS-UCS2-H")).toBeNull();
    expect(asking("standardFontDataUrl", "LiberationSans-Regular.ttf?x")).toBeNull();
    expect(asking("wasmUrl", "quickjs-eval.wasm")).toBeNull();
    expect(asking("iccUrl", "CGATS001Compat-v2-micro.icc")).toBeNull();
    expect(readFrameMessage({ type: "asset", id: 0.5, kind: "wasmUrl", filename: "jbig2.wasm" })).toBeNull();
  });

  it("takes a link only to the web, mail, or a phone", () => {
    for (const url of [
      "https://example.com/a?b#c",
      "http://example.com/",
      "mailto:kim@example.com",
      "tel:+15550100",
    ]) {
      expect(readFrameMessage({ type: "link", url, isNewWindow: false })).toEqual({
        type: "link",
        url,
        isNewWindow: false,
      });
    }
    for (const url of [
      "javascript:alert(1)",
      "data:text/html,hi",
      "blob:null/1",
      "file:///etc/passwd",
      "/notes.txt",
    ]) {
      expect(readFrameMessage({ type: "link", url, isNewWindow: false })).toBeNull();
    }
    expect(readFrameMessage({ type: "link", url: "https://example.com/", isNewWindow: "yes" })).toBeNull();
  });

  it("reads the document's state and the frame's progress", () => {
    expect(readFrameMessage({ type: "booted" })).toEqual({ type: "booted" });
    expect(readFrameMessage({ type: "ready" })).toEqual({ type: "ready" });
    expect(readFrameMessage({ type: "view", pageCount: 3, page: 2, scale: 1.25 })).toEqual({
      type: "view",
      pageCount: 3,
      page: 2,
      scale: 1.25,
    });
    expect(readFrameMessage({ type: "view", pageCount: 0, page: 1, scale: 1 })).toBeNull();
    expect(readFrameMessage({ type: "view", pageCount: 3, page: 2, scale: Number.NaN })).toBeNull();
    expect(readFrameMessage({ type: "view", page: 2, scale: 1.25 })).toBeNull();
    expect(readFrameMessage({ type: "failed", reason: "password" })).toEqual({ type: "failed", reason: "password" });
    expect(readFrameMessage({ type: "failed", reason: "something else" })).toBeNull();
  });

  it("ignores anything that is not one of its messages", () => {
    expect(readFrameMessage(null)).toBeNull();
    expect(readFrameMessage("range")).toBeNull();
    expect(readFrameMessage({ type: "code", code: "alert(1)" })).toBeNull();
    expect(readFrameMessage({ type: "shell:open-link", url: "https://example.com/" })).toBeNull();
  });
});

describe("why a PDF could not be opened", () => {
  it("tells a password apart from a file that cannot be read", () => {
    expect(failureReasonOf({ name: "PasswordException", message: "No password given" })).toBe("password");
    expect(failureReasonOf({ name: "InvalidPDFException", message: "Invalid PDF structure." })).toBe("unreadable");
    expect(failureReasonOf(new Error("anything"))).toBe("unreadable");
    expect(failureReasonOf("a string")).toBe("unreadable");
  });
});
