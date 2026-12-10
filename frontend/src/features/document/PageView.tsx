import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { apiGet, type BlockOut, type PageDetail } from "../../api/client";
import { QueryState } from "../../components/QueryState";

/** ``lang`` for rendered text: only a real language, never "und" (FR-UI-4). */
export const langOf = (code: string | null | undefined): string | undefined =>
  code && code !== "und" ? code : undefined;

function Block({ block, text, highlighted }: { block: BlockOut; text: "normalized" | "original"; highlighted: boolean }) {
  const ref = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (highlighted) {
      ref.current?.scrollIntoView({ block: "center" });
      ref.current?.focus();
    }
  }, [highlighted]);
  const body = text === "normalized" ? block.normalized_text : block.original_text;
  return (
    <li
      ref={ref}
      id={`block-${block.id}`}
      tabIndex={highlighted ? -1 : undefined}
      className={`block${highlighted ? " block--highlight" : ""}`}
      aria-current={highlighted ? "true" : undefined}
    >
      <p className="block__meta small muted">
        {block.block_type}
        {block.language && (
          <>
            {" · "}
            <span className="badge">{block.language}</span>
            {block.is_mixed && " (mixed)"}
          </>
        )}
        {block.confidence != null && ` · OCR confidence ${Math.round(block.confidence * 100)}%`}
        {highlighted && <strong> · evidence</strong>}
      </p>
      <p className="block__text" lang={langOf(block.language)}>
        {body}
      </p>
    </li>
  );
}

/** One page: preview image with block outlines, and its blocks as text (FR-UI-4). */
export function PageView({
  runId,
  pageNumber,
  highlightBlockId,
}: {
  runId: string;
  pageNumber: number;
  highlightBlockId?: string | null;
}) {
  const [text, setText] = useState<"normalized" | "original">("normalized");
  const toggleId = useId();
  const page = useQuery({
    queryKey: ["page", runId, pageNumber],
    queryFn: ({ signal }) => apiGet<PageDetail>(`/runs/${runId}/pages/${String(pageNumber)}`, signal),
  });
  const p = page.data;
  const outlined = p?.blocks.filter((b) => b.bbox && b.bbox.length === 4) ?? [];
  return (
    <QueryState isPending={page.isPending} error={page.error} label={`page ${String(pageNumber)}`} onRetry={() => void page.refetch()}>
      {p && (
        <div className="page">
          {p.has_image && (
            <figure className="page__image">
              <img src={`/api/runs/${runId}/pages/${String(pageNumber)}/image`} alt={`Page ${String(pageNumber)} preview`} />
              {p.width && p.height && outlined.length > 0 && (
                <svg viewBox={`0 0 ${String(p.width)} ${String(p.height)}`} aria-hidden="true" className="page__overlay">
                  {outlined.map((b) => {
                    const [x0, y0, x1, y1] = b.bbox as [number, number, number, number];
                    return (
                      <rect
                        key={b.id}
                        x={x0}
                        y={y0}
                        width={x1 - x0}
                        height={y1 - y0}
                        className={b.id === highlightBlockId ? "bbox bbox--highlight" : "bbox"}
                      />
                    );
                  })}
                </svg>
              )}
            </figure>
          )}
          <div className="page__text">
            <fieldset className="toggle">
              <legend className="small">Text shown</legend>
              <label>
                <input
                  type="radio"
                  name={toggleId}
                  checked={text === "normalized"}
                  onChange={() => {
                    setText("normalized");
                  }}
                />{" "}
                Normalised
              </label>{" "}
              <label>
                <input
                  type="radio"
                  name={toggleId}
                  checked={text === "original"}
                  onChange={() => {
                    setText("original");
                  }}
                />{" "}
                Original
              </label>
            </fieldset>
            <p className="small muted">
              Text source: {p.text_source} · OCR: {p.ocr_status}
              {p.inferred_language && ` · inferred language ${p.inferred_language}`}
            </p>
            {p.blocks.length === 0 ? (
              <p className="muted">No text was found on this page.</p>
            ) : (
              <ol className="blocks">
                {p.blocks.map((b) => (
                  <Block key={b.id} block={b} text={text} highlighted={b.id === highlightBlockId} />
                ))}
              </ol>
            )}
          </div>
        </div>
      )}
    </QueryState>
  );
}
