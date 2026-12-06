import { useQuery } from "@tanstack/react-query";
import { apiGet, runCount, type Health, type RunStatus, type Stats } from "../../api/client";
import { QueryState } from "../../components/QueryState";

const IN_PROGRESS: readonly RunStatus[] = [
  "queued",
  "validating",
  "parsing",
  "ocr_processing",
  "normalizing",
  "detecting_language",
  "extracting_entities",
];

const STATUS_LABEL: Record<Health["status"], string> = {
  ok: "All systems operational",
  degraded: "Running with reduced capability",
  error: "Service unavailable",
};

function SystemStatus() {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => apiGet<Health>("/health", signal),
    refetchInterval: 30_000,
  });
  return (
    <section className="card" aria-labelledby="system-heading">
      <h2 id="system-heading">System</h2>
      <QueryState isPending={health.isPending} error={health.error} label="system status">
        {health.data && (
          <>
            <p className={`pill pill--${health.data.status}`}>{STATUS_LABEL[health.data.status]}</p>
            <dl className="facts">
              <dt>API version</dt>
              <dd>{health.data.version}</dd>
              <dt>Database</dt>
              <dd>
                {health.data.database.status === "ok"
                  ? `ok (schema ${health.data.database.revision ?? "?"})`
                  : `error: schema ${health.data.database.revision ?? "none"}, expected ${health.data.database.head ?? "?"}`}
              </dd>
              <dt>OCR engine</dt>
              <dd>
                {health.data.ocr.status === "unavailable"
                  ? `unavailable (${health.data.ocr.reason ?? "unknown reason"})`
                  : `Tesseract ${health.data.ocr.version ?? ""}`}
              </dd>
              <dt>OCR languages</dt>
              <dd>
                {health.data.ocr.languages.join(", ") || "none"}
                {health.data.ocr.missing_languages.length > 0 && (
                  <span className="warn"> — missing: {health.data.ocr.missing_languages.join(", ")}</span>
                )}
              </dd>
            </dl>
            <p className="muted small">An installed language pack does not guarantee OCR quality for that language.</p>
          </>
        )}
      </QueryState>
    </section>
  );
}

function Counts({ stats }: { stats: Stats }) {
  const inProgress = IN_PROGRESS.reduce((sum, s) => sum + runCount(stats, s), 0);
  const tiles: [string, number][] = [
    ["Documents", stats.documents],
    ["Versions", stats.versions],
    ["Completed runs", runCount(stats, "completed")],
    ["Partial runs", runCount(stats, "partially_completed")],
    ["Failed runs", runCount(stats, "failed")],
    ["In progress", inProgress],
  ];
  return (
    <ul className="tiles">
      {tiles.map(([label, value]) => (
        <li key={label} className="tile">
          <span className="tile__value">{value}</span>
          <span className="tile__label">{label}</span>
        </li>
      ))}
    </ul>
  );
}

function RecentDocuments({ stats }: { stats: Stats }) {
  if (stats.recent_documents.length === 0) {
    return <p className="muted">No documents have been uploaded yet.</p>;
  }
  return (
    <table className="table">
      <thead>
        <tr>
          <th scope="col">Name</th>
          <th scope="col">Uploaded</th>
          <th scope="col">Latest run</th>
        </tr>
      </thead>
      <tbody>
        {stats.recent_documents.map((d) => (
          <tr key={d.id}>
            <td>{d.display_name}</td>
            <td>
              <time dateTime={d.created_at}>{new Date(d.created_at).toLocaleString()}</time>
            </td>
            <td>{d.latest_run_status ?? "not processed"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Dashboard() {
  const stats = useQuery({
    queryKey: ["stats"],
    queryFn: ({ signal }) => apiGet<Stats>("/stats", signal),
    refetchInterval: 10_000,
  });
  return (
    <>
      <h1>Dashboard</h1>
      <div className="grid">
        <section className="card card--wide" aria-labelledby="activity-heading">
          <h2 id="activity-heading">Activity</h2>
          <QueryState isPending={stats.isPending} error={stats.error} label="statistics">
            {stats.data && <Counts stats={stats.data} />}
          </QueryState>
        </section>
        <SystemStatus />
        <section className="card card--wide" aria-labelledby="recent-heading">
          <h2 id="recent-heading">Recent documents</h2>
          <QueryState isPending={stats.isPending} error={stats.error} label="recent documents">
            {stats.data && <RecentDocuments stats={stats.data} />}
          </QueryState>
        </section>
      </div>
    </>
  );
}
