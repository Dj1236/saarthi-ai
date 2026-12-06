// Regenerates src/api/schema.d.ts from the backend's OpenAPI document so the
// frontend cannot drift from the API contract. CI fails if the output changes.
import { execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const backend = new URL("../../backend/", import.meta.url).pathname;
const openapi = execFileSync(
  "uv",
  ["run", "--quiet", "python", "-c", "import json; from app.main import create_app; print(json.dumps(create_app().openapi(), sort_keys=True))"],
  { cwd: backend, encoding: "utf8", env: { ...process.env, SAARTHI_LOG_LEVEL: "WARNING" } },
);
const specPath = join(mkdtempSync(join(tmpdir(), "saarthi-openapi-")), "openapi.json");
writeFileSync(specPath, openapi);
execFileSync("npx", ["openapi-typescript", specPath, "-o", "src/api/schema.d.ts"], { stdio: "inherit" });
