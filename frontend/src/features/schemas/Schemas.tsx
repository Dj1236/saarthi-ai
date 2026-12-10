import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { ApiError, apiGet, apiSend, type SchemaOut } from "../../api/client";
import { QueryState } from "../../components/QueryState";

interface Problem {
  loc: (string | number)[];
  msg: string;
}

/** The server's 422 problems, each at its ``loc`` (the server is the only validator). */
function problemsOf(error: Error | null): Problem[] {
  if (!(error instanceof ApiError)) return [];
  const raw = error.details.errors;
  return Array.isArray(raw) ? (raw as Problem[]) : [];
}

/** Schema list and create (FR-UI-6). The client only checks that the text is JSON. */
export function Schemas() {
  const client = useQueryClient();
  const editorId = useId();
  const hintId = useId();
  const [text, setText] = useState("");
  const [jsonError, setJsonError] = useState<string | null>(null);
  const schemas = useQuery({
    queryKey: ["schemas"],
    queryFn: ({ signal }) => apiGet<SchemaOut[]>("/extraction-schemas", signal),
  });
  const create = useMutation({
    mutationFn: (body: unknown) => apiSend<SchemaOut>("POST", "/extraction-schemas", body),
    onSuccess: () => {
      setText("");
      void client.invalidateQueries({ queryKey: ["schemas"] });
    },
  });
  const onSubmit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    let body: unknown;
    try {
      body = JSON.parse(text);
    } catch {
      setJsonError("This is not valid JSON.");
      return;
    }
    setJsonError(null);
    create.mutate(body);
  };
  const problems = problemsOf(create.error);

  return (
    <>
      <h1>Extraction schemas</h1>
      <section className="card" aria-labelledby="schema-list-heading">
        <h2 id="schema-list-heading">Installed schemas</h2>
        <QueryState isPending={schemas.isPending} error={schemas.error} label="schemas" onRetry={() => void schemas.refetch()}>
          {schemas.data?.length === 0 ? (
            <p className="muted">No schemas yet.</p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Version</th>
                  <th scope="col">Document type</th>
                  <th scope="col">Fields</th>
                </tr>
              </thead>
              <tbody>
                {schemas.data?.map((s) => (
                  <tr key={s.id}>
                    <td>{s.name}</td>
                    <td>{s.version}</td>
                    <td>{s.document_type}</td>
                    <td>{s.definition.fields.map((f) => f.name).join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </QueryState>
      </section>
      <section className="card" aria-labelledby="schema-new-heading">
        <h2 id="schema-new-heading">New schema</h2>
        <form onSubmit={onSubmit}>
          <label htmlFor={editorId}>Schema JSON</label>
          <p id={hintId} className="small muted">
            Schemas cannot be changed once saved: publish a new version instead. The server checks the format.
          </p>
          <textarea
            id={editorId}
            className="editor"
            rows={14}
            spellCheck={false}
            aria-describedby={hintId}
            aria-invalid={jsonError !== null || problems.length > 0}
            value={text}
            onChange={(e) => {
              setText(e.target.value);
            }}
          />
          <p>
            <button type="submit" disabled={create.isPending || !text.trim()}>
              Save schema
            </button>
          </p>
        </form>
        <div aria-live="polite">
          {jsonError && <p className="notice notice--error">{jsonError}</p>}
          {create.isSuccess && <p className="pill pill--ok">Saved.</p>}
          {create.error && (
            <div role="alert" className="notice notice--error">
              <p>
                {create.error.message} {create.error instanceof ApiError && <code>{create.error.code}</code>}
              </p>
              {problems.length > 0 && (
                <ul>
                  {problems.map((p, i) => (
                    <li key={i}>
                      <code>{p.loc.join(".") || "(schema)"}</code>: {p.msg}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      </section>
    </>
  );
}
