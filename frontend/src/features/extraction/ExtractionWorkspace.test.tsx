import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { json, mockApi, renderAt } from "../../test/render";

const run = { id: "r1", run_number: 1, status: "completed", created_at: "2026-12-06T10:00:00Z" };
const schema = { id: "s1", name: "invoice", version: 1, document_type: "invoice", definition: { fields: [] } };
const ext = {
  id: "e1",
  processing_run_id: "r1",
  schema_id: "s1",
  provider: "rule_based",
  provider_version: "saarthi-ext/1",
  status: "completed",
  validation_status: "partial",
  attempts: 1,
  error_code: null,
  error_message: null,
  created_at: "2026-12-06T10:00:00Z",
  started_at: null,
  finished_at: null,
};
const base = { raw_text: null, confidence: null, validation_errors: [], candidates: [], review_status: "unreviewed", reviewed_at: null, sensitive: false, masked: false };
const fields = [
  {
    ...base,
    id: "f1",
    path: "invoice_number",
    status: "extracted",
    method: "rule:label",
    value: "INV-1",
    evidence: { block_id: "b1", page_number: 1, text: "INV-1", start: 12, end: 17 },
  },
  { ...base, id: "f2", path: "currency", status: "missing", method: "rule:label", value: null, evidence: null },
  {
    ...base,
    id: "f3",
    path: "invoice_date",
    status: "ambiguous",
    method: "llm:ollama/qwen3",
    value: null,
    evidence: null,
    candidates: [
      { block_id: "b1", page: 1, start: 0, end: 4, value: "2026-02-01" },
      { block_id: "b1", page: 1, start: 9, end: 13, value: "2026-02-05" },
    ],
  },
];
const page = {
  page_number: 1,
  text_source: "native",
  ocr_status: "not_needed",
  inferred_language: "en",
  has_image: false,
  blocks: [{ id: "b1", sequence: 0, block_type: "paragraph", original_text: "Invoice No: INV-1", normalized_text: "Invoice No: INV-1", bbox: null, confidence: null, language: "en", is_mixed: false }],
};

function api(extra: Record<string, () => Response> = {}) {
  return mockApi({
    "/api/documents/d1/runs": () => json([run]),
    "/api/extraction-schemas": () => json([schema]),
    "/api/health": () => json({ llm: { enabled: false, reachable: null, model: null } }),
    "/api/runs/r1/extractions": () => json([ext]),
    "/api/extractions/e1?reveal=false": () => json({ ...ext, validated_output: null, fields }),
    "/api/runs/r1/pages/1": () => json(page),
    ...extra,
  });
}

describe("ExtractionWorkspace", () => {
  it("lists fields with status text, method label, — for null confidence and candidates", async () => {
    api();
    renderAt("/documents/d1/extract");
    const row = (await screen.findByRole("rowheader", { name: "invoice_number" })).closest("tr") as HTMLElement;
    expect(within(row).getByText("extracted")).toBeInTheDocument();
    expect(within(row).getByText("—")).toBeInTheDocument();
    expect(screen.getByText("model suggestion (ollama/qwen3)")).toBeInTheDocument();
    expect(screen.getByText(/2026-02-01/)).toBeInTheDocument();
    expect(screen.getByText("Extraction completed, output partial")).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /Local model/ })).not.toBeInTheDocument(); // LLM off
  });

  it("Enter on a row shows and focuses the evidence block, and focus can go back", async () => {
    api();
    renderAt("/documents/d1/extract");
    const row = (await screen.findByRole("rowheader", { name: "invoice_number" })).closest("tr") as HTMLElement;
    row.focus();
    await userEvent.keyboard("{Enter}");
    const block = await screen.findByText("Invoice No: INV-1");
    const item = block.closest("li") as HTMLElement;
    expect(item).toHaveClass("block--highlight");
    expect(item).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "Back to the field" }));
    expect(row).toHaveFocus();
  });

  it("cannot accept a field without evidence, and accepts one with evidence", async () => {
    const fetch = api({
      "/api/extractions/e1/fields/f1?reveal=false": () => json({ ...fields[0], review_status: "accepted" }),
    });
    renderAt("/documents/d1/extract");
    await screen.findByRole("rowheader", { name: "currency" });
    expect(screen.getByRole("button", { name: "Accept currency" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Accept invoice_number" }));
    expect(fetch).toHaveBeenCalledWith(
      "/api/extractions/e1/fields/f1?reveal=false",
      expect.objectContaining({ method: "PATCH", body: JSON.stringify({ review_status: "accepted" }) }),
    );
  });

  it("starts an extraction with the chosen schema", async () => {
    const fetch = api({
      "/api/runs/r1/extractions": () => json([]),
      "/api/runs/r1/extractions?": () => json(ext),
    });
    fetch.mockImplementation((url: string, init?: RequestInit) =>
      Promise.resolve(
        init?.method === "POST"
          ? json({ ...ext, status: "queued" }, 202)
          : url === "/api/runs/r1/extractions"
            ? json([])
            : url.startsWith("/api/extractions/e1")
              ? json({ ...ext, validated_output: null, fields })
              : url === "/api/documents/d1/runs"
                ? json([run])
                : url === "/api/health"
                  ? json({ llm: { enabled: true, reachable: true, model: "m" } })
                  : json([schema]),
      ),
    );
    renderAt("/documents/d1/extract");
    expect(await screen.findByText("No extraction yet. Pick a schema and run it.")).toBeInTheDocument();
    expect(await screen.findByRole("option", { name: /Local model/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run extraction" }));
    expect(fetch).toHaveBeenCalledWith(
      "/api/runs/r1/extractions",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ schema_id: "s1", provider: "rule_based" }) }),
    );
    expect(await screen.findByRole("rowheader", { name: "invoice_number" })).toBeInTheDocument();
  });
});
