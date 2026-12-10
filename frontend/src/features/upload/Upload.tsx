import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState, type DragEvent } from "react";
import { Link } from "react-router";
import { ApiError, apiGet, isActive, uploadFile, type RunOut, type UploadResult } from "../../api/client";
import { StatusPill } from "../../components/StatusPill";

interface Item {
  key: string;
  name: string;
  progress: number;
  result?: UploadResult;
  error?: ApiError;
}

/** Live status of the run an upload started (FR-UI-2). */
function RunStatusLine({ runId }: { runId: string }) {
  const run = useQuery({
    queryKey: ["run", runId],
    queryFn: ({ signal }) => apiGet<RunOut>(`/runs/${runId}`, signal),
    refetchInterval: (q) => (isActive(q.state.data?.status) ? 1000 : false),
  });
  if (!run.data) return <span className="muted">checking status…</span>;
  return (
    <>
      <StatusPill status={run.data.status} />
      {run.data.error_code && <span className="warn"> {run.data.error_message}</span>}
    </>
  );
}

function ItemRow({ item }: { item: Item }) {
  const r = item.result;
  return (
    <li className="upload-item">
      <span className="upload-item__name">{item.name}</span>{" "}
      {item.error ? (
        <span role="alert" className="notice--error">
          Upload refused: {item.error.message} <code>{item.error.code}</code>
        </span>
      ) : r ? (
        <>
          {r.duplicate && <span className="muted">already uploaded; </span>}
          <Link to={`/documents/${r.document.id}`}>open</Link>{" "}
          {r.run ? <RunStatusLine runId={r.run.id} /> : <span className="muted">no new run</span>}
        </>
      ) : (
        <progress max={1} value={item.progress} aria-label={`Uploading ${item.name}`} />
      )}
    </li>
  );
}

/** Drag-and-drop or pick files; the server validates everything (FR-UI-2). */
export function Upload() {
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [over, setOver] = useState(false);
  const [announcement, setAnnouncement] = useState("");
  const client = useQueryClient();

  const update = (key: string, patch: Partial<Item>) => {
    setItems((all) => all.map((i) => (i.key === key ? { ...i, ...patch } : i)));
  };

  const send = (files: FileList | null) => {
    for (const file of Array.from(files ?? [])) {
      const key = `${file.name}-${String(Date.now())}-${String(Math.random())}`;
      setItems((all) => [{ key, name: file.name, progress: 0 }, ...all]);
      uploadFile("/documents", file, (progress) => {
        update(key, { progress });
      })
        .then((result) => {
          update(key, { result, progress: 1 });
          setAnnouncement(`${file.name} uploaded.`);
          void client.invalidateQueries({ queryKey: ["documents"] });
        })
        .catch((error: unknown) => {
          const e = error instanceof ApiError ? error : new ApiError(0, "upload_failed", "Upload failed.", null);
          update(key, { error: e });
          setAnnouncement(`${file.name} was refused: ${e.message}`);
        });
    }
    if (input.current) input.current.value = "";
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    send(e.dataTransfer.files);
  };

  return (
    <section className="card" aria-labelledby="upload-heading">
      <h2 id="upload-heading">Upload</h2>
      <div
        className={`dropzone${over ? " dropzone--over" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => {
          setOver(false);
        }}
        onDrop={onDrop}
      >
        <label htmlFor={inputId}>Choose files</label>
        <input
          id={inputId}
          ref={input}
          type="file"
          multiple
          accept=".pdf,.docx,.txt,.png,.jpg,.jpeg"
          onChange={(e) => {
            send(e.target.files);
          }}
        />
        <p className="muted small">or drop them here. PDF, DOCX, TXT, PNG or JPEG.</p>
      </div>
      <p aria-live="polite" className="visually-hidden">
        {announcement}
      </p>
      {items.length > 0 && <ul className="upload-list">{items.map((i) => <ItemRow key={i.key} item={i} />)}</ul>}
    </section>
  );
}
