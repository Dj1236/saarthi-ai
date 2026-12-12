import { useQuery } from "@tanstack/react-query";
import { useId } from "react";
import { Link, useSearchParams } from "react-router";
import { apiGet, type Passage, type SearchResult } from "../../api/client";
import { QueryState } from "../../components/QueryState";

const LANGUAGES = ["en", "hi", "gu", "mr", "ne"];
const REASON: Record<string, string> = {
  no_terms: "The query has no searchable words.",
  no_match: "No indexed passage contains these words.",
};
const DENSE_NOTE: Record<SearchResult["dense"], string | null> = {
  used: null,
  disabled: "Semantic search is turned off on this server; these are keyword results.",
  unavailable: "The embedding model could not be reached; these are keyword results only.",
  not_built: "Embeddings are not built yet; these are keyword results only.",
};

function Result({ p }: { p: Passage }) {
  return (
    <li className="card">
      <p className="small">
        <strong>#{p.rank}</strong> <Link to={`/documents/${p.document_id}`}>{p.display_name}</Link>, page {p.page_number}
        {p.matched_terms.length > 0 && <span className="muted"> · matched: {p.matched_terms.join(", ")}</span>}
      </p>
      <p className="passage" lang={p.language ?? undefined}>
        {p.text}
      </p>
    </li>
  );
}

/** Passage search over indexed documents (SECOND_HALF_PLAN M5). Scores are ranks, not probabilities. */
export function Search() {
  const [params, setParams] = useSearchParams();
  const qId = useId();
  const modeId = useId();
  const langId = useId();
  const q = params.get("q") ?? "";
  const mode = params.get("mode") ?? "lexical";
  const language = params.get("language") ?? "";
  const query = new URLSearchParams({ q, k: "10", mode });
  if (language) query.set("language", language);
  const key = query.toString();

  const search = useQuery({
    queryKey: ["search", key],
    queryFn: ({ signal }) => apiGet<SearchResult>(`/search?${key}`, signal),
    enabled: q.trim() !== "",
  });

  const onSubmit = (e: { preventDefault: () => void; currentTarget: HTMLFormElement }) => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const next = new URLSearchParams();
    for (const f of ["q", "mode", "language"]) {
      const v = data.get(f);
      if (typeof v === "string" && v.trim()) next.set(f, v.trim());
    }
    setParams(next);
  };

  const data = search.data;
  return (
    <>
      <h1>Search</h1>
      <form className="filters" onSubmit={onSubmit} key={key}>
        <span className="field">
          <label htmlFor={qId}>Search text</label>
          <input id={qId} name="q" type="search" maxLength={500} required defaultValue={q} />
        </span>
        <span className="field">
          <label htmlFor={modeId}>Mode</label>
          <select id={modeId} name="mode" defaultValue={mode}>
            <option value="lexical">keyword</option>
            <option value="hybrid">keyword + semantic</option>
          </select>
        </span>
        <span className="field">
          <label htmlFor={langId}>Passage language</label>
          <select id={langId} name="language" defaultValue={language}>
            <option value="">any</option>
            {LANGUAGES.map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </select>
        </span>
        <button type="submit">Search</button>
      </form>
      {q.trim() !== "" && (
        <QueryState isPending={search.isPending} error={search.error} label="results" onRetry={() => void search.refetch()}>
          {data && (
            <section aria-labelledby="results-heading">
              <h2 id="results-heading">Results</h2>
              <p role="status" className="muted">
                {data.results.length === 0 ? (REASON[data.reason ?? ""] ?? "No passages matched.") : `${data.results.length} passages.`}
              </p>
              {data.mode === "hybrid" && DENSE_NOTE[data.dense] && <p className="notice">{DENSE_NOTE[data.dense]}</p>}
              {data.stale_documents > 0 && (
                <p className="notice">
                  {data.stale_documents} document(s) have an outdated index and were not searched. Rebuild the index from
                  the document page.
                </p>
              )}
              <ol className="plain results">
                {data.results.map((p) => (
                  <Result key={p.chunk_ids.join("+")} p={p} />
                ))}
              </ol>
            </section>
          )}
        </QueryState>
      )}
    </>
  );
}
