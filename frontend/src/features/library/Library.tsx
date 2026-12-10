import { useInfiniteQuery } from "@tanstack/react-query";
import { useId } from "react";
import { Link, useSearchParams } from "react-router";
import { apiGet, isActive, type DocumentPage, type RunStatus } from "../../api/client";
import { QueryState } from "../../components/QueryState";
import { StatusPill } from "../../components/StatusPill";
import { Upload } from "../upload/Upload";

const FILTERS = ["q", "type", "status", "language", "inferred_language"] as const;
const TYPES = ["pdf", "docx", "txt", "png", "jpg"];
const STATUSES: RunStatus[] = ["queued", "parsing", "completed", "partially_completed", "failed", "cancelled"];
const LANGUAGES = ["en", "hi", "gu", "mr", "ne", "und"];

function Select({ name, label, options, value }: { name: string; label: string; options: string[]; value: string }) {
  const id = useId();
  return (
    <span className="field">
      <label htmlFor={id}>{label}</label>
      <select id={id} name={name} defaultValue={value}>
        <option value="">any</option>
        {options.map((o) => (
          <option key={o} value={o}>
            {o.replaceAll("_", " ")}
          </option>
        ))}
      </select>
    </span>
  );
}

/** Document library: filters, cursor pagination, upload (FR-UI-2, FR-UI-3). */
export function Library() {
  const [params, setParams] = useSearchParams();
  const searchId = useId();
  const query = new URLSearchParams();
  for (const f of FILTERS) {
    const v = params.get(f);
    if (v) query.set(f, v);
  }
  const key = query.toString();

  const docs = useInfiniteQuery({
    queryKey: ["documents", key],
    queryFn: ({ pageParam, signal }) => {
      const q = new URLSearchParams(query);
      if (pageParam) q.set("cursor", pageParam);
      return apiGet<DocumentPage>(`/documents?${q.toString()}`, signal);
    },
    initialPageParam: "",
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: (q) =>
      q.state.data?.pages.some((p) => p.items.some((d) => isActive(d.latest_run_status))) ? 2000 : false,
  });

  const onSubmit = (e: { preventDefault: () => void; currentTarget: HTMLFormElement }) => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const next = new URLSearchParams();
    for (const f of FILTERS) {
      const v = data.get(f);
      if (typeof v === "string" && v.trim()) next.set(f, v.trim());
    }
    setParams(next);
  };

  const items = docs.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <>
      <h1>Documents</h1>
      <Upload />
      <section className="card" aria-labelledby="library-heading">
        <h2 id="library-heading">Library</h2>
        <form className="filters" onSubmit={onSubmit} key={key}>
          <span className="field">
            <label htmlFor={searchId}>Name contains</label>
            <input id={searchId} name="q" type="search" defaultValue={params.get("q") ?? ""} />
          </span>
          <Select name="type" label="Type" options={TYPES} value={params.get("type") ?? ""} />
          <Select name="status" label="Status" options={STATUSES} value={params.get("status") ?? ""} />
          <Select name="language" label="Detected language" options={LANGUAGES} value={params.get("language") ?? ""} />
          <Select
            name="inferred_language"
            label="Inferred language"
            options={LANGUAGES}
            value={params.get("inferred_language") ?? ""}
          />
          <button type="submit">Apply filters</button>
        </form>
        <QueryState isPending={docs.isPending} error={docs.error} label="documents" onRetry={() => void docs.refetch()}>
          {items.length === 0 ? (
            <p className="muted">{key ? "No documents match these filters." : "No documents yet. Upload one above."}</p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Type</th>
                  <th scope="col">Uploaded</th>
                  <th scope="col">Detected language</th>
                  <th scope="col">Inferred language</th>
                  <th scope="col">Pages</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {items.map((d) => (
                  <tr key={d.id}>
                    <td>
                      <Link to={`/documents/${d.id}`}>{d.display_name}</Link>
                    </td>
                    <td>{d.latest_version.extension}</td>
                    <td>{new Date(d.created_at).toLocaleString()}</td>
                    <td>{d.primary_language ?? "—"}</td>
                    <td>{d.inferred_language ?? "—"}</td>
                    <td>{d.page_count ?? "—"}</td>
                    <td>
                      <StatusPill status={d.latest_run_status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {docs.hasNextPage && (
            <button type="button" onClick={() => void docs.fetchNextPage()} disabled={docs.isFetchingNextPage}>
              {docs.isFetchingNextPage ? "Loading…" : "Load more"}
            </button>
          )}
        </QueryState>
      </section>
    </>
  );
}
