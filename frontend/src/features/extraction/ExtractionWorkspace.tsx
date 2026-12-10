import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState, type KeyboardEvent } from "react";
import { Link, useParams } from "react-router";
import {
  ApiError,
  apiGet,
  apiSend,
  isActive,
  type ExtractionDetail,
  type ExtractionRunOut,
  type FieldOut,
  type Health,
  type RunOut,
  type SchemaOut,
} from "../../api/client";
import { QueryState } from "../../components/QueryState";
import { PageView } from "../document/PageView";

const DONE = ["completed", "failed"];

/** A value as text: the API sends it already typed and, when sensitive, masked. */
function show(value: unknown): string {
  if (value === null || value === undefined) return "—";
  return typeof value === "string" ? value : JSON.stringify(value);
}

function MethodLabel({ method }: { method: string }) {
  // Model output is always labelled as a suggestion (M4-PLAN §5.4), never mixed with rules.
  if (method.startsWith("llm:"))
    return (
      <span className="badge badge--llm">
        model suggestion ({method.slice(4)})
      </span>
    );
  return <>{method}</>;
}

function FieldRow({
  field,
  selected,
  onSelect,
  onReview,
  rowRef,
}: {
  field: FieldOut;
  selected: boolean;
  onSelect: () => void;
  onReview: (status: "accepted" | "rejected") => void;
  rowRef: (el: HTMLTableRowElement | null) => void;
}) {
  const onKeyDown = (e: KeyboardEvent<HTMLTableRowElement>) => {
    if (e.key === "Enter" && e.target === e.currentTarget) onSelect();
  };
  const ev = field.evidence;
  return (
    <>
      <tr
        ref={rowRef}
        tabIndex={0}
        aria-selected={selected}
        className={selected ? "row--selected" : undefined}
        onClick={onSelect}
        onKeyDown={onKeyDown}
      >
        <th scope="row">{field.path}</th>
        <td>
          {show(field.value)}
          {field.masked && <span className="muted small"> (masked)</span>}
        </td>
        <td>
          <span className={`pill pill--field-${field.status}`}>
            {field.status.replaceAll("_", " ")}
          </span>
        </td>
        <td>
          <MethodLabel method={field.method} />
        </td>
        <td>
          {field.confidence == null
            ? "—"
            : `${String(Math.round(field.confidence * 100))}%`}
        </td>
        <td>
          {ev ? <q>{ev.text}</q> : <span className="muted">no evidence</span>}
        </td>
        <td className="review">
          <span className="small">{field.review_status}</span>{" "}
          <button
            type="button"
            disabled={!ev || field.review_status === "accepted"}
            onClick={(e) => {
              e.stopPropagation();
              onReview("accepted");
            }}
          >
            Accept <span className="visually-hidden">{field.path}</span>
          </button>{" "}
          <button
            type="button"
            disabled={field.review_status === "rejected"}
            onClick={(e) => {
              e.stopPropagation();
              onReview("rejected");
            }}
          >
            Reject <span className="visually-hidden">{field.path}</span>
          </button>
        </td>
      </tr>
      {field.candidates.length > 1 && (
        <tr className="candidates">
          <td colSpan={7}>
            <span className="small muted">Candidates: </span>
            {field.candidates.map((c, i) => (
              <span key={i} className="small">
                {i > 0 && "; "}
                {"value" in c ? show(c.value) : "invalid"} (page {show(c.page)})
              </span>
            ))}
          </td>
        </tr>
      )}
    </>
  );
}

function Fields({
  extractionId,
  runId,
}: {
  extractionId: string;
  runId: string;
}) {
  const client = useQueryClient();
  const [reveal, setReveal] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const rows = useRef(new Map<string, HTMLTableRowElement>());
  const revealId = useId();
  const key = ["extraction", extractionId, reveal];
  const detail = useQuery({
    queryKey: key,
    queryFn: ({ signal }) =>
      apiGet<ExtractionDetail>(
        `/extractions/${extractionId}?reveal=${String(reveal)}`,
        signal,
      ),
    refetchInterval: (q) =>
      q.state.data && DONE.includes(q.state.data.status) ? false : 1000,
  });
  const review = useMutation({
    mutationFn: ({
      id,
      status,
    }: {
      id: string;
      status: "accepted" | "rejected";
    }) =>
      apiSend<FieldOut>(
        "PATCH",
        `/extractions/${extractionId}/fields/${id}?reveal=${String(reveal)}`,
        {
          review_status: status,
        },
      ),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: ["extraction", extractionId] }),
  });
  const d = detail.data;
  const field = d?.fields.find((f) => f.id === selected);
  const back = () => {
    if (selected) rows.current.get(selected)?.focus();
  };
  return (
    <QueryState
      isPending={detail.isPending}
      error={detail.error}
      label="extraction"
      onRetry={() => void detail.refetch()}
    >
      {d && (
        <>
          <p aria-live="polite">
            Extraction {d.status.replaceAll("_", " ")}
            {d.validation_status && `, output ${d.validation_status}`}
            {d.error_message && `: ${d.error_message}`}
          </p>
          {d.status === "completed" && (
            <>
              <p>
                <input
                  id={revealId}
                  type="checkbox"
                  checked={reveal}
                  onChange={(e) => {
                    setReveal(e.target.checked);
                  }}
                />{" "}
                <label htmlFor={revealId}>Reveal sensitive fields</label>
              </p>
              {review.error && (
                <p role="alert" className="notice notice--error">
                  {review.error.message}{" "}
                  {review.error instanceof ApiError && (
                    <code>{review.error.code}</code>
                  )}
                </p>
              )}
              <div className="workspace">
                {/* Scrolls inside its column so a wide table never slides under the source panel. */}
                <div
                  className="table-scroll"
                  role="region"
                  aria-label="Extracted fields"
                  tabIndex={0}
                >
                  <table className="table fields">
                    <caption className="small muted">
                      Select a row (click or Enter) to show its source.
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">Field</th>
                        <th scope="col">Value</th>
                        <th scope="col">Status</th>
                        <th scope="col">Method</th>
                        <th scope="col">Confidence</th>
                        <th scope="col">Evidence</th>
                        <th scope="col">Review</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.fields.map((f) => (
                        <FieldRow
                          key={f.id}
                          field={f}
                          selected={f.id === selected}
                          onSelect={() => {
                            setSelected(f.id);
                          }}
                          onReview={(status) => {
                            review.mutate({ id: f.id, status });
                          }}
                          rowRef={(el) => {
                            if (el) rows.current.set(f.id, el);
                            else rows.current.delete(f.id);
                          }}
                        />
                      ))}
                    </tbody>
                  </table>
                </div>
                <section
                  className="card evidence"
                  aria-labelledby="evidence-heading"
                >
                  <h2 id="evidence-heading">Source</h2>
                  {!field ? (
                    <p className="muted">
                      Select a field to see where it came from.
                    </p>
                  ) : !field.evidence ? (
                    <p>
                      <strong>{field.path}</strong> has no source evidence.{" "}
                      <button type="button" onClick={back}>
                        Back to the field
                      </button>
                    </p>
                  ) : (
                    <>
                      <p className="small">
                        <strong>{field.path}</strong>: page{" "}
                        {field.evidence.page_number}, characters{" "}
                        {field.evidence.start}–{field.evidence.end}.{" "}
                        <button type="button" onClick={back}>
                          Back to the field
                        </button>
                      </p>
                      <PageView
                        runId={runId}
                        pageNumber={field.evidence.page_number}
                        highlightBlockId={field.evidence.block_id}
                      />
                    </>
                  )}
                </section>
              </div>
            </>
          )}
        </>
      )}
    </QueryState>
  );
}

/** Extraction workspace: pick a schema, run it, review fields against their source (FR-UI-5). */
export function ExtractionWorkspace() {
  const { id = "" } = useParams();
  const client = useQueryClient();
  const schemaId = useId();
  const providerId = useId();
  const [chosen, setChosen] = useState<string | null>(null);
  const runs = useQuery({
    queryKey: ["runs", id],
    queryFn: ({ signal }) => apiGet<RunOut[]>(`/documents/${id}/runs`, signal),
  });
  const run = runs.data?.at(-1);
  const schemas = useQuery({
    queryKey: ["schemas"],
    queryFn: ({ signal }) => apiGet<SchemaOut[]>("/extraction-schemas", signal),
  });
  const health = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => apiGet<Health>("/health", signal),
  });
  const extractions = useQuery({
    queryKey: ["extractions", run?.id],
    queryFn: ({ signal }) =>
      apiGet<ExtractionRunOut[]>(`/runs/${run?.id ?? ""}/extractions`, signal),
    enabled: !!run,
  });
  const start = useMutation({
    mutationFn: (body: { schema_id: string; provider: string }) =>
      apiSend<ExtractionRunOut>(
        "POST",
        `/runs/${run?.id ?? ""}/extractions`,
        body,
      ),
    onSuccess: (out) => {
      setChosen(out.id);
      void client.invalidateQueries({ queryKey: ["extractions", run?.id] });
    },
  });
  const current = chosen ?? extractions.data?.at(-1)?.id ?? null;
  const onRun = (e: {
    preventDefault: () => void;
    currentTarget: HTMLFormElement;
  }) => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const schema = data.get("schema");
    const provider = data.get("provider");
    start.mutate({
      schema_id: typeof schema === "string" ? schema : "",
      provider: typeof provider === "string" ? provider : "rule_based",
    });
  };
  const llm = health.data?.llm.enabled === true;

  return (
    <>
      <p className="small">
        <Link to={`/documents/${id}`}>Back to the document</Link>
      </p>
      <h1>Extract fields</h1>
      <QueryState
        isPending={runs.isPending || schemas.isPending}
        error={runs.error ?? schemas.error}
        label="extraction setup"
        onRetry={() => {
          void runs.refetch();
          void schemas.refetch();
        }}
      >
        {!run ||
        isActive(run.status) ||
        run.status === "failed" ||
        run.status === "cancelled" ? (
          <p className="muted">
            This document has no finished run to extract from.
          </p>
        ) : (
          <>
            <form className="filters" onSubmit={onRun}>
              <span className="field">
                <label htmlFor={schemaId}>Schema</label>
                <select id={schemaId} name="schema" required>
                  {schemas.data?.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} v{s.version} ({s.document_type})
                    </option>
                  ))}
                </select>
              </span>
              <span className="field">
                <label htmlFor={providerId}>Provider</label>
                <select id={providerId} name="provider">
                  <option value="rule_based">Rule-based</option>
                  {llm && (
                    <option value="ollama">
                      Local model (suggestions, optional)
                    </option>
                  )}
                </select>
              </span>
              <button type="submit" disabled={start.isPending}>
                Run extraction
              </button>
            </form>
            {start.error && (
              <p role="alert" className="notice notice--error">
                {start.error.message}{" "}
                {start.error instanceof ApiError && (
                  <code>{start.error.code}</code>
                )}
              </p>
            )}
            {current ? (
              <Fields key={current} extractionId={current} runId={run.id} />
            ) : (
              <p className="muted">
                No extraction yet. Pick a schema and run it.
              </p>
            )}
          </>
        )}
      </QueryState>
    </>
  );
}
