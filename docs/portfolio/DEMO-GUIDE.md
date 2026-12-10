# Saarthi AI: demo guide (local, ~10 minutes)

**Prerequisites:** macOS or Linux, Python 3.12 with `uv`, Node 22, and Tesseract with `eng`, `hin` and `guj`. Ollama with `qwen3:4b-instruct-2507-q4_K_M` is optional. Everything runs locally and nothing is paid for.

```sh
git clone <repo> saarthi && cd saarthi
scripts/setup.sh                 # uv sync --locked, npm ci, alembic upgrade head
scripts/dev.sh                   # API on 127.0.0.1:8000, UI on http://127.0.0.1:5173
```

For step 9, start the API with the model enabled instead: `SAARTHI_LLM_PROVIDER=ollama scripts/dev.sh`.

| # | Do | Show |
|---|---|---|
| 1 | Open the dashboard; `curl 127.0.0.1:8000/api/health` | Real database and OCR state. `llm.enabled` is false unless opted in |
| 2 | **Documents**, upload `data/evaluation/extraction/inv-en-txt.txt` and `inv-hi-scan.pdf` | The run moves through its statuses: queued, parsing, … , completed |
| 3 | Open a document | Pages and blocks show both original and normalised text, plus the detected and the *inferred* language |
| 4 | Entities panel | GSTIN, phone and PAN are masked by default. The checksum is a format check, not identity verification |
| 5 | **Extract fields**, pick `invoice v1`, then **Run extraction** | Per-field status, method, evidence quote. Confidence shows "—" for rules, because it is not calibrated |
| 6 | Select a row (Enter) | The source block is highlighted and focused. "Back to the field" returns focus to the row |
| 7 | Accept a field; try to accept a `missing` one | Accept works with evidence. Without evidence it is disabled, and the API returns 409 |
| 8 | Upload `neg-injection-en.txt` and `neg-ambiguous-en.txt`, then extract | The injection prose changes nothing. Two conflicting totals show as `ambiguous` |
| 9 | With Ollama enabled, choose provider `ollama` | Values are labelled "model suggestion". Unless they are grounded at a field position they are `needs_review` |
| 10 | **Schemas**: paste invalid JSON-schema fields | Field-level errors appear inline |
| 11 | Reprocess the document | Both runs appear in the history |

The scripted version of this journey, which also checks Ollama unavailable → `provider_unavailable`, cancellation and log redaction, is `uv run --project backend python scripts/acceptance/m4_functional.py`. Its last recorded run is in `docs/acceptance/`.
