import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { vi } from "vitest";
import { routes } from "../app/router";

export const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

/** Route fetch calls by exact URL; unmatched URLs fail loudly. Returns the mock to inspect calls. */
export function mockApi(responses: Record<string, () => Response>) {
  const fn = vi.fn((url: string) => {
    const r = responses[url];
    if (!r) return Promise.reject(new TypeError(`unmocked ${url}`));
    return Promise.resolve(r());
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

export function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <RouterProvider router={createMemoryRouter(routes, { initialEntries: [path] })} />
    </QueryClientProvider>,
  );
}
