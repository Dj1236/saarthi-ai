import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { DocumentListItem } from "../../api/client";
import { json, mockApi, renderAt } from "../../test/render";

const doc: DocumentListItem = {
  id: "d1",
  display_name: "बिल-2041.pdf",
  created_at: "2026-12-06T10:00:00Z",
  latest_version: {
    id: "v1",
    version_number: 1,
    original_filename: "बिल-2041.pdf",
    extension: "pdf",
    detected_mime: "application/pdf",
    client_mime: null,
    size_bytes: 2048,
    sha256: "x",
    created_at: "2026-12-06T10:00:00Z",
  },
  latest_run_status: "completed",
  page_count: 2,
  primary_language: "hi",
  inferred_language: "hi",
};

describe("Library", () => {
  it("lists documents with language, pages and status as text", async () => {
    mockApi({ "/api/documents?": () => json({ items: [doc], next_cursor: null }) });
    renderAt("/documents");
    const link = await screen.findByRole("link", { name: "बिल-2041.pdf" });
    expect(link).toHaveAttribute("href", "/documents/d1");
    const row = link.closest("tr");
    expect(row).not.toBeNull();
    const cells = within(row as HTMLElement).getAllByRole("cell").map((c) => c.textContent);
    expect(cells).toEqual(["बिल-2041.pdf", "pdf", expect.any(String), "hi", "hi", "2", "completed"]);
  });

  it("shows an empty state, then filters through the query string", async () => {
    const api = mockApi({
      "/api/documents?": () => json({ items: [], next_cursor: null }),
      "/api/documents?q=inv&inferred_language=gu": () => json({ items: [], next_cursor: null }),
    });
    renderAt("/documents");
    expect(await screen.findByText("No documents yet. Upload one above.")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Name contains"), "inv");
    await userEvent.selectOptions(screen.getByLabelText("Inferred language"), "gu");
    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByText("No documents match these filters.")).toBeInTheDocument();
    expect(api).toHaveBeenCalledWith("/api/documents?q=inv&inferred_language=gu", expect.anything());
  });

  it("pages with the cursor", async () => {
    mockApi({
      "/api/documents?": () => json({ items: [doc], next_cursor: "c1" }),
      "/api/documents?cursor=c1": () => json({ items: [{ ...doc, id: "d2", display_name: "second.txt" }], next_cursor: null }),
    });
    renderAt("/documents");
    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    expect(await screen.findByText("second.txt")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  });

  it("shows the error with a retry that works", async () => {
    let calls = 0;
    mockApi({
      "/api/documents?": () =>
        ++calls === 1
          ? json({ error: { code: "internal_error", message: "Boom.", request_id: "r1" } }, 500)
          : json({ items: [doc], next_cursor: null }),
    });
    renderAt("/documents");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load documents. Boom.");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("link", { name: "बिल-2041.pdf" })).toBeInTheDocument();
  });
});
