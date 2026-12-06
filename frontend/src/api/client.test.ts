import { describe, expect, it, vi } from "vitest";
import { ApiError, apiGet } from "./client";

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

describe("apiGet", () => {
  it("returns parsed JSON on success", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ ok: 1 })));
    await expect(apiGet("/health")).resolves.toEqual({ ok: 1 });
    expect(fetch).toHaveBeenCalledWith("/api/health", expect.anything());
  });

  it("maps the error envelope to ApiError with code and request id", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(
          { error: { code: "not_found", message: "Document not found.", request_id: "r1" } },
          404,
          { "X-Request-ID": "r1" },
        ),
      ),
    );
    const error = await apiGet("/documents/x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 404, code: "not_found", message: "Document not found.", requestId: "r1" });
  });

  it("handles non-JSON failures without throwing a parse error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html>Bad Gateway</html>", { status: 502 })));
    await expect(apiGet("/health")).rejects.toMatchObject({ status: 502, code: "http_error" });
  });

  it("reports network failures as network_error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(apiGet("/health")).rejects.toMatchObject({ code: "network_error", status: 0 });
  });
});
