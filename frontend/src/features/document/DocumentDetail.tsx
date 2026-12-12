import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import {
  ApiError,
  apiGet,
  apiSend,
  isActive,
  type DeleteResult,
  type DocumentOut,
  type EntityOut,
  type IndexStatus,
  type PageOut,
  type RunOut,
} from "../../api/client";
import { QueryState } from "../../components/QueryState";
import { StatusPill } from "../../components/StatusPill";
import { PageView } from "./PageView";

function Entities({ runId }: { runId: string }) {
  const [reveal, setReveal] = useState(false);
  const revealId = useId();
  const entities = useQuery({
    queryKey: ["entities", runId, reveal],
    queryFn: ({ signal }) => apiGet<EntityOut[]>(`/runs/${runId}/entities?reveal=${String(reveal)}`, signal),
  });
  return (
    <section className="card" aria-labelledby="entities-heading">
      <h2 id="entities-heading">Entities</h2>
      <p>
        <input
          id={revealId}
          type="checkbox"
          checked={reveal}
          onChange={(e) => {
            setReveal(e.target.checked);
          }}
        />{" "}
        <label htmlFor={revealId}>Reveal sensitive values (Aadhaar-like, PAN, phone)</label>
      </p>
      <QueryState isPending={entities.isPending} error={entities.error} label="entities" onRetry={() => void entities.refetch()}>
        {entities.data?.length === 0 ? (
          <p className="muted">No entities were found.</p>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Type</th>
                <th scope="col">Text</th>
                <th scope="col">Value</th>
                <th scope="col">Page</th>
                <th scope="col">Checksum</th>
              </tr>
            </thead>
            <tbody>
              {entities.data?.map((e) => (
                <tr key={e.id}>
                  <td>{e.entity_type.replaceAll("_", " ")}</td>
                  <td>
                    {e.text}
                    {e.masked && <span className="muted small"> (masked)</span>}
                  </td>
                  <td>{e.normalized_value ?? "—"}</td>
                  <td>{e.page_number}</td>
                  <td>{e.checksum_valid == null ? "—" : e.checksum_valid ? "format valid" : "format invalid"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="small muted">A valid checksum means only that the number is well-formed. It is not identity or authenticity verification.</p>
      </QueryState>
    </section>
  );
}

function Pages({ run }: { run: RunOut }) {
  const [current, setCurrent] = useState(1);
  const pickId = useId();
  const pages = useQuery({
    queryKey: ["pages", run.id],
    queryFn: ({ signal }) => apiGet<PageOut[]>(`/runs/${run.id}/pages`, signal),
  });
  const count = pages.data?.length ?? 0;
  return (
    <section className="card" aria-labelledby="pages-heading">
      <h2 id="pages-heading">Pages</h2>
      <QueryState isPending={pages.isPending} error={pages.error} label="pages" onRetry={() => void pages.refetch()}>
        {count === 0 ? (
          <p className="muted">This run has no pages.</p>
        ) : (
          <>
            <nav className="pager" aria-label="Page navigator">
              <button type="button" disabled={current <= 1} onClick={() => { setCurrent(current - 1); }}>
                Previous page
              </button>
              <label htmlFor={pickId}>Page</label>
              <select id={pickId} value={current} onChange={(e) => { setCurrent(Number(e.target.value)); }}>
                {pages.data?.map((p) => (
                  <option key={p.page_number} value={p.page_number}>
                    {p.page_number}
                  </option>
                ))}
              </select>
              <span className="muted"> of {count}</span>
              <button type="button" disabled={current >= count} onClick={() => { setCurrent(current + 1); }}>
                Next page
              </button>
            </nav>
            <PageView runId={run.id} pageNumber={current} />
          </>
        )}
      </QueryState>
    </section>
  );
}

const INDEX_TEXT: Record<IndexStatus["status"], string> = {
  indexed: "Indexed",
  stale: "Outdated: not searched until rebuilt",
  not_indexed: "Not indexed",
  no_completed_run: "Nothing to index yet (no completed run)",
};

function SearchIndex({ documentId }: { documentId: string }) {
  const client = useQueryClient();
  const status = useQuery({
    queryKey: ["index", documentId],
    queryFn: ({ signal }) => apiGet<IndexStatus>(`/documents/${documentId}/index`, signal),
  });
  const rebuild = useMutation({
    mutationFn: () => apiSend<IndexStatus>("POST", `/documents/${documentId}/index`),
    onSuccess: (data) => {
      client.setQueryData(["index", documentId], data);
    },
  });
  return (
    <section className="card" aria-labelledby="index-heading">
      <h2 id="index-heading">Search index</h2>
      <QueryState isPending={status.isPending} error={status.error} label="index status" onRetry={() => void status.refetch()}>
        {status.data && (
          <>
            <dl className="facts">
              <dt>Status</dt>
              <dd>{INDEX_TEXT[status.data.status]}</dd>
              <dt>Passages</dt>
              <dd>{status.data.chunk_count ?? "—"}</dd>
              <dt>Indexed at</dt>
              <dd>{status.data.indexed_at ? new Date(status.data.indexed_at).toLocaleString() : "—"}</dd>
            </dl>
            {status.data.status !== "no_completed_run" && (
              <button type="button" onClick={() => { rebuild.mutate(); }} disabled={rebuild.isPending}>
                {rebuild.isPending ? "Rebuilding…" : "Rebuild index"}
              </button>
            )}
            {rebuild.error && (
              <p role="alert" className="notice notice--error">
                {rebuild.error.message}
              </p>
            )}
          </>
        )}
      </QueryState>
    </section>
  );
}

function RunFacts({ run }: { run: RunOut }) {
  const warnings = run.warnings as unknown[];
  return (
    <dl className="facts">
      <dt>Status</dt>
      <dd>
        <StatusPill status={run.status} />
        {run.error_message && <span className="warn"> {run.error_message} ({run.error_code})</span>}
      </dd>
      <dt>Pages</dt>
      <dd>{run.page_count ?? "—"}</dd>
      <dt>Detected language</dt>
      <dd>{run.primary_language ?? "—"}</dd>
      <dt>Inferred language</dt>
      <dd>
        {run.inferred_language ?? "—"}
        {run.language_inference?.reason && <span className="muted small"> ({run.language_inference.reason})</span>}
      </dd>
      <dt>Entities</dt>
      <dd>{run.entity_count ?? "not computed"}</dd>
      <dt>Warnings</dt>
      <dd>{warnings.length}</dd>
    </dl>
  );
}

/** Document detail: versions, runs, live progress, pages and entities (FR-UI-4). */
export function DocumentDetail() {
  const { id = "" } = useParams();
  const client = useQueryClient();
  const doc = useQuery({
    queryKey: ["document", id],
    queryFn: ({ signal }) => apiGet<DocumentOut>(`/documents/${id}`, signal),
  });
  const runs = useQuery({
    queryKey: ["runs", id],
    queryFn: ({ signal }) => apiGet<RunOut[]>(`/documents/${id}/runs`, signal),
    refetchInterval: (q) => (q.state.data?.some((r) => isActive(r.status)) ? 1000 : false),
  });
  const latest = runs.data?.at(-1);
  const latestVersion = doc.data?.versions.at(-1);


  const refresh = () => {
    void client.invalidateQueries({ queryKey: ["runs", id] });
    void client.invalidateQueries({ queryKey: ["document", id] });
  };
  const reprocess = useMutation({
    mutationFn: (versionId: string) => apiSend<RunOut>("POST", `/versions/${versionId}/runs`),
    onSuccess: refresh,
  });
  const cancel = useMutation({
    mutationFn: (runId: string) => apiSend<RunOut>("POST", `/runs/${runId}/cancel`),
    onSuccess: refresh,
  });
  const navigate = useNavigate();
  const remove = useMutation({
    mutationFn: () => apiSend<DeleteResult>("DELETE", `/documents/${id}`),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["documents"] });
      void navigate("/documents");
    },
  });
  const onDelete = () => {
    if (window.confirm("Delete this document permanently? Its versions, runs, extractions and search index are removed. This cannot be undone.")) {
      remove.mutate();
    }
  };
  const actionError = reprocess.error ?? cancel.error ?? remove.error;

  return (
    <QueryState isPending={doc.isPending} error={doc.error} label="document" onRetry={() => void doc.refetch()}>
      {doc.data && (
        <>
          <p className="small">
            <Link to="/documents">All documents</Link>
          </p>
          <h1>{doc.data.display_name}</h1>
          <p aria-live="polite" className="visually-hidden">
            {latest && `Run status: ${latest.status.replaceAll("_", " ")}`}
          </p>
          <div className="actions">
            {latest && isActive(latest.status) ? (
              <button type="button" onClick={() => { cancel.mutate(latest.id); }} disabled={cancel.isPending || latest.cancel_requested}>
                {latest.cancel_requested ? "Cancelling…" : "Cancel run"}
              </button>
            ) : (
              latestVersion && (
                <button type="button" onClick={() => { reprocess.mutate(latestVersion.id); }} disabled={reprocess.isPending}>
                  Reprocess
                </button>
              )
            )}
            {latest && (latest.status === "completed" || latest.status === "partially_completed") && (
              <Link to={`/documents/${id}/extract`} className="button-link">
                Extract fields
              </Link>
            )}
            <button type="button" className="danger" onClick={onDelete} disabled={remove.isPending}>
              Delete document
            </button>
          </div>
          {actionError && (
            <p role="alert" className="notice notice--error">
              {actionError.message} {actionError instanceof ApiError && <code>{actionError.code}</code>}
            </p>
          )}
          <div className="grid">
            <section className="card" aria-labelledby="run-heading">
              <h2 id="run-heading">Latest run</h2>
              <QueryState isPending={runs.isPending} error={runs.error} label="runs" onRetry={() => void runs.refetch()}>
                {latest ? <RunFacts run={latest} /> : <p className="muted">No runs yet.</p>}
              </QueryState>
            </section>
            <section className="card" aria-labelledby="versions-heading">
              <h2 id="versions-heading">Versions</h2>
              <ol className="plain">
                {doc.data.versions.map((v) => (
                  <li key={v.id}>
                    v{v.version_number}: {v.original_filename} ({v.extension}, {Math.ceil(v.size_bytes / 1024)} KiB)
                  </li>
                ))}
              </ol>
            </section>
          </div>
          <section className="card" aria-labelledby="history-heading">
            <h2 id="history-heading">Run history</h2>
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Run</th>
                  <th scope="col">Status</th>
                  <th scope="col">Error</th>
                  <th scope="col">Started</th>
                </tr>
              </thead>
              <tbody>
                {runs.data?.map((r) => (
                  <tr key={r.id}>
                    <td>#{r.run_number}</td>
                    <td>
                      <StatusPill status={r.status} />
                    </td>
                    <td>{r.error_message ?? "—"}</td>
                    <td>{new Date(r.created_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          {latest && !isActive(latest.status) && latest.status !== "failed" && latest.status !== "cancelled" && (
            <>
              <Pages run={latest} />
              <Entities runId={latest.id} />
              <SearchIndex documentId={id} />
            </>
          )}
        </>
      )}
    </QueryState>
  );
}
