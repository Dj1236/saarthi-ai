import type { components } from "./schema";

export type Health = components["schemas"]["Health"];
export type Stats = components["schemas"]["Stats"];
export type RunStatus = components["schemas"]["RunStatus"];

/** Run count for a status; the API returns every status, but the schema types it as a map. */
export function runCount(stats: Stats, status: RunStatus): number {
  return stats.runs_by_status[status] ?? 0;
}

/** An API failure carrying the backend's stable error code and request ID. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(status: number, code: string, message: string, requestId: string | null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

interface ErrorEnvelope {
  error?: { code?: unknown; message?: unknown; request_id?: unknown };
}

async function toApiError(response: Response): Promise<ApiError> {
  const requestId = response.headers.get("x-request-id");
  let body: ErrorEnvelope = {};
  try {
    body = (await response.json()) as ErrorEnvelope;
  } catch {
    // Non-JSON failure (e.g. proxy error page): fall through to a generic error.
  }
  const code = typeof body.error?.code === "string" ? body.error.code : "http_error";
  const message =
    typeof body.error?.message === "string" ? body.error.message : `Request failed (${response.status}).`;
  return new ApiError(response.status, code, message, requestId);
}

export async function apiGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, { headers: { Accept: "application/json" }, signal: signal ?? null });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiError(0, "network_error", "Cannot reach the Saarthi API. Is the backend running?", null);
  }
  if (!response.ok) throw await toApiError(response);
  return (await response.json()) as T;
}
