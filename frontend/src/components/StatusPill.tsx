import type { RunStatus } from "../api/client";

const TONE: Partial<Record<RunStatus, string>> = {
  completed: "ok",
  partially_completed: "degraded",
  failed: "error",
  cancelled: "degraded",
};

/** Run status as text and colour (NFR-10): the text alone carries the meaning. */
export function StatusPill({ status }: { status: RunStatus | null | undefined }) {
  if (!status) return <span className="pill">not processed</span>;
  return <span className={`pill pill--${TONE[status] ?? "active"}`}>{status.replaceAll("_", " ")}</span>;
}
