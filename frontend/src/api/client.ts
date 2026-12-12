import type { components } from "./schema";

export type Health = components["schemas"]["Health"];
export type Stats = components["schemas"]["Stats"];
export type RunStatus = components["schemas"]["RunStatus"];
export type DocumentPage = components["schemas"]["DocumentPage"];
export type DocumentListItem = components["schemas"]["DocumentListItem"];
export type DocumentOut = components["schemas"]["DocumentOut"];
export type UploadResult = components["schemas"]["UploadResult"];
export type RunOut = components["schemas"]["RunOut"];
export type PageOut = components["schemas"]["PageOut"];
export type PageDetail = components["schemas"]["PageDetail"];
export type BlockOut = components["schemas"]["BlockOut"];
export type EntityOut = components["schemas"]["EntityOut"];
export type SchemaOut = components["schemas"]["SchemaOut"];
export type ExtractionRunOut = components["schemas"]["ExtractionRunOut"];
export type ExtractionDetail = components["schemas"]["ExtractionDetail"];
export type FieldOut = components["schemas"]["FieldOut"];
export type SearchResult = components["schemas"]["SearchResult"];
export type Passage = components["schemas"]["Passage"];
export type IndexStatus = components["schemas"]["IndexStatus"];
export type DeleteResult = components["schemas"]["DeleteResult"];
export type QaOut = components["schemas"]["QaOut"];
export type Citation = components["schemas"]["Citation"];

/** A run in one of these states will not change again (SPEC FR-JOB-1). */
export const TERMINAL: readonly RunStatus[] = ["completed", "partially_completed", "failed", "cancelled"];
export const isActive = (status: RunStatus | null | undefined): boolean =>
  status != null && !TERMINAL.includes(status);

/** Run count for a status; the API returns every status, but the schema types it as a map. */
export function runCount(stats: Stats, status: RunStatus): number {
  return stats.runs_by_status[status] ?? 0;
}

/** An API failure carrying the backend's stable error code and request ID. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly details: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null,
    details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
  }
}

interface ErrorEnvelope {
  error?: { code?: unknown; message?: unknown; request_id?: unknown; details?: unknown };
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
  const details = typeof body.error?.details === "object" && body.error.details !== null ? body.error.details : {};
  return new ApiError(response.status, code, message, requestId, details as Record<string, unknown>);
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

/** POST/PATCH/DELETE with an optional JSON body; errors become ApiError like apiGet. */
export async function apiSend<T>(method: "POST" | "PATCH" | "DELETE", path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: { Accept: "application/json", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined ? null : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network_error", "Cannot reach the Saarthi API. Is the backend running?", null);
  }
  if (!response.ok) throw await toApiError(response);
  return (await response.json()) as T;
}

/** Multipart upload with progress (fetch has no upload progress, so this uses XHR). */
export function uploadFile(path: string, file: File, onProgress: (fraction: number) => void): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api${path}`);
    xhr.setRequestHeader("Accept", "application/json");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onerror = () => {
      reject(new ApiError(0, "network_error", "Cannot reach the Saarthi API. Is the backend running?", null));
    };
    xhr.onload = () => {
      const response = new Response(xhr.responseText, {
        status: xhr.status,
        headers: { "x-request-id": xhr.getResponseHeader("x-request-id") ?? "" },
      });
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(JSON.parse(xhr.responseText) as UploadResult);
      } else {
        void toApiError(response).then(reject);
      }
    };
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
}
