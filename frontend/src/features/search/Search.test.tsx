import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Passage, SearchResult } from "../../api/client";
import { json, mockApi, renderAt } from "../../test/render";

const passage: Passage = {
  chunk_ids: ["c1"],
  document_id: "d1",
  display_name: "notice-hi.txt",
  run_id: "r1",
  page_number: 2,
  text: "निरीक्षण 12 मार्च को होगा।",
  blocks: [],
  language: "hi",
  rank: 1,
  lexical_rank: 1,
  dense_rank: null,
  lexical_score: 3.2,
  dense_score: null,
  matched_terms: ["निरीक्षण"],
};
const result = (over: Partial<SearchResult> = {}): SearchResult => ({
  query_terms: ["निरीक्षण"],
  mode: "lexical",
  dense: "disabled",
  results: [passage],
  reason: null,
  stale_documents: 0,
  ...over,
});
const url = (q: string, extra = "") => `/api/search?q=${encodeURIComponent(q).replaceAll("%20", "+")}&k=10&mode=lexical${extra}`;

describe("Search", () => {
  it("does not call the API before a query, then shows passages with lang and a document link", async () => {
    const api = mockApi({ [url("निरीक्षण")]: () => json(result()) });
    renderAt("/search");
    expect(api).not.toHaveBeenCalled();
    await userEvent.type(screen.getByLabelText("Search text"), "निरीक्षण");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const list = await screen.findByRole("list");
    const item = within(list).getByRole("listitem");
    expect(within(item).getByRole("link", { name: "notice-hi.txt" })).toHaveAttribute("href", "/documents/d1");
    expect(within(item).getByText("निरीक्षण 12 मार्च को होगा।")).toHaveAttribute("lang", "hi");
    expect(screen.getByRole("status")).toHaveTextContent("1 passages.");
  });

  it("explains an empty result and a stale index", async () => {
    mockApi({
      [url("fee", "&language=gu")]: () =>
        json(result({ results: [], reason: "no_match", stale_documents: 2 })),
    });
    renderAt("/search?q=fee&language=gu");
    expect(await screen.findByText("No indexed passage contains these words.")).toHaveAttribute("role", "status");
    expect(screen.getByText(/2 document\(s\) have an outdated index/)).toBeInTheDocument();
  });

  it("says when hybrid fell back to keyword results", async () => {
    mockApi({
      "/api/search?q=fee&k=10&mode=hybrid": () => json(result({ mode: "hybrid", dense: "unavailable" })),
    });
    renderAt("/search?q=fee&mode=hybrid");
    expect(await screen.findByText(/could not be reached; these are keyword results only/)).toBeInTheDocument();
  });

  it("shows an API error with retry", async () => {
    mockApi({ [url("x")]: () => json({ error: { code: "validation_error", message: "Bad query." } }, 422) });
    renderAt("/search?q=x");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load results. Bad query.");
  });
});
