import type { ReactNode } from "react";
import { ApiError } from "../api/client";

interface Props {
  isPending: boolean;
  error: Error | null;
  label: string;
  children: ReactNode;
  /** Shows a retry button with the error (AC-4.9). */
  onRetry?: () => void;
}

/** Uniform loading and error rendering for a data-backed section. */
export function QueryState({ isPending, error, label, children, onRetry }: Props) {
  if (error) {
    const requestId = error instanceof ApiError ? error.requestId : null;
    return (
      <div role="alert" className="notice notice--error">
        <strong>Could not load {label}.</strong> {error.message}
        {requestId && <span className="muted"> (request {requestId})</span>}
        {onRetry && (
          <>
            {" "}
            <button type="button" onClick={onRetry}>
              Retry
            </button>
          </>
        )}
      </div>
    );
  }
  if (isPending) {
    return (
      <p className="muted" role="status">
        Loading {label}…
      </p>
    );
  }
  return <>{children}</>;
}
