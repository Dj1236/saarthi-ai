import { useMutation, useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { apiGet, apiSend, type Citation, type QaOut } from "../../api/client";
import { QueryState } from "../../components/QueryState";
import { langOf, PageView } from "../document/PageView";

const DONE: QaOut["status"][] = [
  "answered",
  "partially_supported",
  "insufficient_evidence",
  "conflicting_evidence",
  "model_unavailable",
  "failed",
];

const STATUS_TEXT: Record<QaOut["status"], string> = {
  queued: "Waiting for the answer model…",
  answering: "Looking for evidence and asking the model…",
  answered: "Answered. Every claim below has a checked quote.",
  partially_supported: "Partly answered. Some of the model's claims had no checkable quote; they are listed apart.",
  insufficient_evidence: "The documents do not contain enough evidence to answer this question.",
  conflicting_evidence: "The documents disagree. Both sides are shown with their quotes.",
  model_unavailable: "The answer model is unavailable, so there is no answer. The passages that were found are below.",
  failed: "The question could not be answered.",
};

function CitationView({ c, lang }: { c: Citation; lang: string | undefined }) {
  return (
    <section className="card" aria-labelledby={`cite-${c.passage_id}-${String(c.start)}`}>
      <h3 id={`cite-${c.passage_id}-${String(c.start)}`}>
        <Link to={`/documents/${c.document_id}`}>{c.display_name}</Link>, page {c.page_number}
      </h3>
      <blockquote className="passage" lang={lang}>
        {c.quote}
      </blockquote>
      <PageView runId={c.run_id} pageNumber={c.page_number} highlightBlockId={c.block_id} />
    </section>
  );
}

function Answer({ qa }: { qa: QaOut }) {
  const [open, setOpen] = useState<Citation | null>(null);
  let n = 0;
  const numbered = qa.claims.map((claim) => ({ claim, cites: claim.citations.map((c) => ({ c, n: ++n })) }));
  return (
    <>
      <p role="status" className={qa.status === "answered" ? "" : "notice"}>
        {STATUS_TEXT[qa.status]}
        {qa.error_code && <code> {qa.error_code}</code>}
      </p>
      {numbered.length > 0 && (
        <section aria-labelledby="answer-heading">
          <h2 id="answer-heading">Answer</h2>
          <p className="small muted">
            The wording is the model's. Only the numbered quotes are checked against the documents.
          </p>
          <ul className="plain">
            {numbered.map(({ claim, cites }) => (
              <li key={cites.map((x) => x.n).join()}>
                {claim.text}{" "}
                {cites.map(({ c, n: i }) => (
                  <button
                    key={i}
                    type="button"
                    className="cite"
                    aria-pressed={open === c}
                    aria-label={`Citation ${String(i)}: ${c.display_name}, page ${String(c.page_number)}`}
                    onClick={() => { setOpen(open === c ? null : c); }}
                  >
                    [{i}]
                  </button>
                ))}
              </li>
            ))}
          </ul>
          {qa.conflicts.length > 0 && (
            <>
              <h3>How they differ (model wording)</h3>
              <ul className="plain">
                {qa.conflicts.map((t) => (
                  <li key={t}>{t}</li>
                ))}
              </ul>
            </>
          )}
          {open && (
            <CitationView c={open} lang={langOf(qa.passages.find((p) => p.passage_id === open.passage_id)?.language)} />
          )}
        </section>
      )}
      {qa.unsupported_claims.length > 0 && (
        <details>
          <summary>Not verified ({qa.unsupported_claims.length}): claims without a checkable quote</summary>
          <ul className="plain">
            {qa.unsupported_claims.map((u, i) => (
              <li key={i}>{u.text}</li>
            ))}
          </ul>
        </details>
      )}
      {qa.passages.length > 0 && (
        <details open={qa.status === "model_unavailable"}>
          <summary>Passages searched ({qa.passages.length})</summary>
          <ol className="plain results">
            {qa.passages.map((p) => (
              <li key={p.passage_id} className="card">
                <p className="small">
                  {p.passage_id}: <Link to={`/documents/${p.document_id}`}>{p.display_name}</Link>, page {p.page_number}
                </p>
                <p className="passage" lang={langOf(p.language)}>
                  {p.text}
                </p>
              </li>
            ))}
          </ol>
        </details>
      )}
    </>
  );
}

/** Grounded Q&A (SECOND_HALF_PLAN M6): answers only with quotes the server has checked. */
export function Ask() {
  const [params, setParams] = useSearchParams();
  const qId = useId();
  const id = params.get("id");
  const ask = useMutation({
    mutationFn: (question: string) => apiSend<QaOut>("POST", "/questions", { question }),
    onSuccess: (qa) => { setParams({ id: qa.id }); },
  });
  const qa = useQuery({
    queryKey: ["question", id],
    queryFn: ({ signal }) => apiGet<QaOut>(`/questions/${id ?? ""}`, signal),
    enabled: id !== null,
    refetchInterval: (q) => (q.state.data && DONE.includes(q.state.data.status) ? false : 1000),
  });
  const onSubmit = (e: { preventDefault: () => void; currentTarget: HTMLFormElement }) => {
    e.preventDefault();
    const v = new FormData(e.currentTarget).get("question");
    if (typeof v === "string" && v.trim()) ask.mutate(v.trim());
  };
  return (
    <>
      <h1>Ask your documents</h1>
      <form className="filters" onSubmit={onSubmit}>
        <span className="field field--wide">
          <label htmlFor={qId}>Question</label>
          <textarea id={qId} name="question" rows={2} maxLength={500} required defaultValue={qa.data?.question ?? ""} key={qa.data?.id} />
        </span>
        <button type="submit" disabled={ask.isPending}>
          Ask
        </button>
      </form>
      {ask.error && (
        <p role="alert" className="notice notice--error">
          {ask.error.message}
        </p>
      )}
      {id && (
        <QueryState isPending={qa.isPending} error={qa.error} label="the answer" onRetry={() => void qa.refetch()}>
          {qa.data && <Answer qa={qa.data} />}
        </QueryState>
      )}
    </>
  );
}
