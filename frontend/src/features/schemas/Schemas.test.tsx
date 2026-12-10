import { fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { json, mockApi, renderAt } from "../../test/render";

describe("Schemas", () => {
  it("lists schemas and shows the server's 422 errors at each loc", async () => {
    const fetch = mockApi({
      "/api/extraction-schemas": () => json([{ id: "s1", name: "invoice", version: 1, document_type: "invoice", definition: { fields: [{ name: "total" }] } }]),
    });
    renderAt("/schemas");
    expect(await screen.findByRole("cell", { name: "total" })).toBeInTheDocument();
    fetch.mockImplementationOnce(() =>
      Promise.resolve(
        json(
          {
            error: {
              code: "invalid_schema",
              message: "The schema definition is invalid.",
              details: { errors: [{ loc: ["fields", 0, "values"], msg: "enum fields need values", type: "value_error" }] },
            },
          },
          422,
        ),
      ),
    );
    fireEvent.change(screen.getByLabelText("Schema JSON"), { target: { value: '{"name": "x"}' } });
    await userEvent.click(screen.getByRole("button", { name: "Save schema" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("invalid_schema");
    expect(alert).toHaveTextContent("fields.0.values: enum fields need values");
    expect(screen.getByLabelText("Schema JSON")).toHaveAttribute("aria-invalid", "true");
  });

  it("rejects text that is not JSON without calling the server", async () => {
    const fetch = mockApi({ "/api/extraction-schemas": () => json([]) });
    renderAt("/schemas");
    expect(await screen.findByText("No schemas yet.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Schema JSON"), { target: { value: "{nope" } });
    await userEvent.click(screen.getByRole("button", { name: "Save schema" }));
    expect(screen.getByText("This is not valid JSON.")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
