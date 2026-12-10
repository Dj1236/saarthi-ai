import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { json, mockApi, renderAt } from "../../test/render";

/** Minimal XHR double: answers every send with the queued (status, body). */
function fakeXhr(status: number, body: unknown) {
  class Fake {
    status = 0;
    responseText = "";
    upload: { onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = {
      onprogress: null,
    };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    open = vi.fn();
    setRequestHeader = vi.fn();
    getResponseHeader = () => "req-1";
    send() {
      this.upload.onprogress?.({ lengthComputable: true, loaded: 5, total: 10 });
      setTimeout(() => {
        this.status = status;
        this.responseText = JSON.stringify(body);
        this.onload?.();
      }, 0);
    }
  }
  vi.stubGlobal("XMLHttpRequest", Fake);
}

const empty = () => json({ items: [], next_cursor: null });

describe("Upload", () => {
  it("shows the server's error code and message", async () => {
    mockApi({ "/api/documents?": empty });
    fakeXhr(415, { error: { code: "unsupported_file_type", message: "This file type is not supported." } });
    renderAt("/documents");
    const file = new File(["MZ"], "program.pdf", { type: "application/pdf" });
    await userEvent.upload(await screen.findByLabelText("Choose files"), file);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Upload refused: This file type is not supported.");
    expect(alert).toHaveTextContent("unsupported_file_type");
    expect(await screen.findByText("program.pdf was refused: This file type is not supported.")).toBeInTheDocument();
  });

  it("links the new document and polls its run status", async () => {
    mockApi({
      "/api/documents?": empty,
      "/api/runs/r1": () => json({ id: "r1", status: "completed", error_code: null, error_message: null }),
    });
    fakeXhr(201, { duplicate: false, document: { id: "d1" }, version: { id: "v1" }, run: { id: "r1" } });
    renderAt("/documents");
    await userEvent.upload(await screen.findByLabelText("Choose files"), new File(["hi"], "a.txt"));
    expect(await screen.findByRole("link", { name: "open" })).toHaveAttribute("href", "/documents/d1");
    expect(await screen.findByText("completed", { selector: ".pill" })).toBeInTheDocument();
  });
});
