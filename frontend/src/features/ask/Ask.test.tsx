import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { QaOut } from "../../api/client";
import { json, mockApi, renderAt } from "../../test/render";

const passage = {
  passage_id: "P1",
  document_id: "d1",
  display_name: "fee-hi.txt",
  page_number: 1,
  language: "hi",
  text: "पानी कनेक्शन शुल्क 450 रुपये है।",
};
const citation = {
  passage_id: "P1",
  document_id: "d1",
  display_name: "fee-hi.txt",
  run_id: "r1",
  page_number: 1,
  block_id: "b1",
  start: 0,
  end: 31,
  quote: "पानी कनेक्शन शुल्क 450 रुपये है",
};
const qa = (over: Partial<QaOut> = {}): QaOut => ({
  id: "q1",
  question: "What is the fee?",
  status: "answered",
  model: "qwen3:4b-instruct-2507-q4_K_M",
  document_ids: null,
  passages: [passage],
  claims: [{ text: "The fee is Rs. 450.", citations: [citation] }],
  unsupported_claims: [],
  rejected_citations: 0,
  conflicts: [],
  error_code: null,
  created_at: "2026-12-12T10:00:00Z",
  finished_at: "2026-12-12T10:00:05Z",
  ...over,
});
const page = {
  page_number: 1,
  text_source: "native",
  ocr_status: "not_needed",
  inferred_language: "hi",
  has_image: false,
  blocks: [
    {
      id: "b1",
      sequence: 0,
      block_type: "paragraph",
      original_text: passage.text,
      normalized_text: passage.text,
      bbox: null,
      confidence: null,
      language: "hi",
      is_mixed: false,
    },
  ],
};

describe("Ask", () => {
  it("asks, polls until done, and opens a citation on its highlighted block", async () => {
    let polls = 0;
    const api = mockApi({
      "/api/questions": () => json(qa({ status: "queued", claims: [], passages: [] }), 202),
      "/api/questions/q1": () => json(++polls === 1 ? qa({ status: "answering", claims: [], passages: [] }) : qa()),
      "/api/runs/r1/pages/1": () => json(page),
    });
    renderAt("/ask");
    await userEvent.type(screen.getByLabelText("Question"), "What is the fee?");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText(/Answered\. Every claim below has a checked quote/, {}, { timeout: 3000 })).toBeInTheDocument();
    expect(api).toHaveBeenCalledWith("/api/questions", expect.objectContaining({ method: "POST", body: JSON.stringify({ question: "What is the fee?" }) }));
    await userEvent.click(screen.getByRole("button", { name: "Citation 1: fee-hi.txt, page 1" }));
    const quote = screen.getByText(citation.quote, { selector: "blockquote" });
    expect(quote).toHaveAttribute("lang", "hi");
    const block = await screen.findByRole("listitem", { current: true });
    expect(within(block).getByText(/evidence/)).toBeInTheDocument();
  });

  it("abstains in plain words and shows no answer", async () => {
    mockApi({ "/api/questions/q1": () => json(qa({ status: "insufficient_evidence", claims: [], passages: [] })) });
    renderAt("/ask?id=q1");
    expect(await screen.findByText("The documents do not contain enough evidence to answer this question.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Answer" })).not.toBeInTheDocument();
  });

  it("keeps unverified claims apart and shows passages when the model is down", async () => {
    mockApi({
      "/api/questions/q1": () =>
        json(
          qa({
            status: "model_unavailable",
            error_code: "provider_unavailable",
            claims: [],
            unsupported_claims: [{ text: "The fee is zero.", rejected: [{ passage_id: "P9", reason: "unknown_passage" }] }],
          }),
        ),
    });
    renderAt("/ask?id=q1");
    expect(await screen.findByText(/answer model is unavailable/)).toBeInTheDocument();
    expect(screen.getByText("Not verified (1): claims without a checkable quote")).toBeInTheDocument();
    expect(screen.getByText(passage.text)).toBeVisible();
    expect(screen.getByText(passage.text)).toHaveAttribute("lang", "hi");
  });
});
