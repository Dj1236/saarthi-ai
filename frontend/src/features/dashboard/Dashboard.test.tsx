import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";
import type { Health, Stats } from "../../api/client";
import { routes } from "../../app/router";

const zeroRuns: Stats["runs_by_status"] = {
  queued: 0,
  validating: 0,
  parsing: 0,
  ocr_processing: 0,
  normalizing: 0,
  detecting_language: 0,
  extracting_entities: 0,
  completed: 0,
  partially_completed: 0,
  failed: 0,
  cancelled: 0,
};

const health: Health = {
  status: "degraded",
  version: "0.1.0",
  database: { status: "ok", revision: "abc123", head: "abc123" },
  ocr: { status: "degraded", engine: "tesseract", version: "5.5.5", languages: ["eng"], missing_languages: ["guj"], reason: "missing_languages" },
  llm: { enabled: false, reachable: null, model: null },
};

function mockApi(responses: Record<string, Response | (() => Response)>) {
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
      const r = responses[url];
      if (!r) return Promise.reject(new TypeError(`unmocked ${url}`));
      return Promise.resolve(typeof r === "function" ? r() : r);
    }),
  );
}

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={createMemoryRouter(routes, { initialEntries: [path] })} />
    </QueryClientProvider>,
  );
}

describe("Dashboard", () => {
  it("renders counts, recent documents and system status from the API", async () => {
    mockApi({
      "/api/stats": () =>
        json({
          documents: 2,
          versions: 3,
          runs_by_status: { ...zeroRuns, completed: 4, failed: 1, parsing: 2 },
          recent_documents: [
            { id: "d1", display_name: "बिल-2041.pdf", created_at: "2026-12-06T10:00:00Z", latest_run_status: "completed" },
          ],
        }),
      "/api/health": () => json(health),
    });
    renderAt("/");

    const activity = await screen.findByRole("region", { name: "Activity" });
    await within(activity).findByText("Documents");
    const tile = (label: string) => within(activity).getByText(label).previousElementSibling?.textContent;
    expect(tile("Documents")).toBe("2");
    expect(tile("Completed runs")).toBe("4");
    expect(tile("Failed runs")).toBe("1");
    expect(tile("In progress")).toBe("2");

    expect(await screen.findByText("बिल-2041.pdf")).toBeInTheDocument();
    expect(await screen.findByText("Running with reduced capability")).toBeInTheDocument();
    expect(screen.getByText(/missing: guj/)).toBeInTheDocument();
  });

  it("shows an empty state when no documents exist", async () => {
    mockApi({
      "/api/stats": () => json({ documents: 0, versions: 0, runs_by_status: zeroRuns, recent_documents: [] }),
      "/api/health": () => json(health),
    });
    renderAt("/");
    expect(await screen.findByText("No documents have been uploaded yet.")).toBeInTheDocument();
  });

  it("shows the API error message and request id when loading fails", async () => {
    mockApi({
      "/api/stats": () =>
        json({ error: { code: "internal_error", message: "An internal error occurred." } }, 500, { "X-Request-ID": "req-42" }),
      "/api/health": () => json(health),
    });
    renderAt("/");
    const alerts = await screen.findAllByRole("alert");
    expect(alerts[0]).toHaveTextContent("Could not load statistics.");
    expect(alerts[0]).toHaveTextContent("request req-42");
  });

  it("renders document names as text, never as HTML", async () => {
    mockApi({
      "/api/stats": () =>
        json({
          documents: 1,
          versions: 1,
          runs_by_status: zeroRuns,
          recent_documents: [{ id: "x", display_name: '<img src=x onerror="alert(1)">', created_at: "2026-12-06T10:00:00Z", latest_run_status: null }],
        }),
      "/api/health": () => json(health),
    });
    renderAt("/");
    expect(await screen.findByText('<img src=x onerror="alert(1)">')).toBeInTheDocument();
    expect(document.querySelector("img")).toBeNull();
  });

  it("shows a loading state before data arrives", () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => undefined)));
    renderAt("/");
    expect(screen.getByText("Loading statistics…")).toBeInTheDocument();
  });
});

describe("Routing", () => {
  it("renders a not-found page for unknown routes", () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => undefined)));
    renderAt("/nope");
    expect(screen.getByRole("heading", { name: "Page not found" })).toBeInTheDocument();
  });
});
