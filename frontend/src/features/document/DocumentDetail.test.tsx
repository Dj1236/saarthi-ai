import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { json, mockApi, renderAt } from "../../test/render";

const run = {
  id: "r1",
  run_number: 1,
  status: "completed",
  cancel_requested: false,
  page_count: 1,
  primary_language: "und",
  inferred_language: "gu",
  language_inference: { reason: null },
  entity_count: 1,
  warnings: [],
  error_code: null,
  error_message: null,
  created_at: "2026-12-06T10:00:00Z",
};
const doc = {
  id: "d1",
  display_name: "form.txt",
  created_at: "2026-12-06T10:00:00Z",
  versions: [{ id: "v1", version_number: 1, original_filename: "form.txt", extension: "txt", size_bytes: 900 }],
  latest_run: null,
};
const block = {
  id: "b1",
  sequence: 0,
  block_type: "paragraph",
  original_text: "નામ:  આશા",
  normalized_text: "નામ: આશા",
  bbox: null,
  confidence: null,
  language: "gu",
  is_mixed: false,
};
const page = { page_number: 1, text_source: "native", ocr_status: "not_needed", inferred_language: "gu", has_image: false };
const entity = {
  id: "e1",
  block_id: "b1",
  page_number: 1,
  entity_type: "phone",
  text: "XXXXX X3210",
  normalized_value: "XXXXXX3210",
  checksum_valid: null,
  sensitive: true,
  masked: true,
};

function api(overrides: Record<string, () => Response> = {}) {
  return mockApi({
    "/api/documents/d1": () => json(doc),
    "/api/documents/d1/runs": () => json([run]),
    "/api/runs/r1/pages": () => json([page]),
    "/api/runs/r1/pages/1": () => json({ ...page, blocks: [block] }),
    "/api/runs/r1/entities?reveal=false": () => json([entity]),
    "/api/runs/r1/entities?reveal=true": () =>
      json([{ ...entity, text: "98765 43210", normalized_value: "9876543210", masked: false }]),
    ...overrides,
  });
}

describe("DocumentDetail", () => {
  it("shows run facts, versions, history and the page text with its lang", async () => {
    api();
    renderAt("/documents/d1");
    expect(await screen.findByRole("heading", { name: "form.txt" })).toBeInTheDocument();
    const facts = await screen.findByRole("region", { name: "Latest run" });
    expect(within(facts).getByText("gu")).toBeInTheDocument();
    expect(screen.getByText("Run status: completed")).toBeInTheDocument(); // aria-live region
    const text = await screen.findByText("નામ: આશા");
    expect(text).toHaveAttribute("lang", "gu");
    await userEvent.click(screen.getByLabelText("Original"));
    expect(screen.getByText("નામ:  આશા", { normalizer: (s) => s })).toBeInTheDocument();
  });

  it("masks entities until reveal is chosen", async () => {
    api();
    renderAt("/documents/d1");
    expect(await screen.findByText("XXXXX X3210")).toBeInTheDocument();
    expect(screen.getByText("(masked)")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText(/Reveal sensitive values/));
    expect(await screen.findByText("98765 43210")).toBeInTheDocument();
  });

  it("reprocesses and offers cancel while a run is active", async () => {
    let runs = [run];
    const fetch = api({
      "/api/documents/d1/runs": () => json(runs),
      "/api/versions/v1/runs": () => {
        runs = [run, { ...run, id: "r2", run_number: 2, status: "queued" }];
        return json(runs[1], 202);
      },
    });
    renderAt("/documents/d1");
    await userEvent.click(await screen.findByRole("button", { name: "Reprocess" }));
    expect(await screen.findByRole("button", { name: "Cancel run" })).toBeInTheDocument();
    expect(screen.getByText("#2")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith("/api/versions/v1/runs", expect.objectContaining({ method: "POST" }));
  });

  it("shows a missing document as an error with retry", async () => {
    mockApi({
      "/api/documents/d1": () => json({ error: { code: "not_found", message: "Document not found." } }, 404),
      "/api/documents/d1/runs": () => json({ error: { code: "not_found", message: "Document not found." } }, 404),
    });
    renderAt("/documents/d1");
    expect(await screen.findByRole("alert")).toHaveTextContent("Document not found.");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });
});
