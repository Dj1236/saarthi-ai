# Retrieval evaluation (M5)

> **SYNTHETIC, NOT REVIEWED, PRELIMINARY.** The assistant wrote every template and generated every document and query. No person has checked them. Notices are short, clean TXT/DOCX (no PDFs or scans), and facts follow six sentence templates, so word overlap between queries and passages is higher than in real use. Results say nothing about real documents.

- Corpus: `data/evaluation/retrieval/` from `scripts/eval/gen_retrieval_dataset.py` (seed 52026): 31 notices (EN 10, HI 10, GU 10 plus revised notices; every 4th is DOCX), 72 facts, 156 queries. Smaller than the plan's targets (~60 docs, ~150 queries): the key pools only allow 72 unique facts.
- Runner: `scripts/eval/run_retrieval_eval.py` starts the real API on a fresh data dir, uploads every notice, waits for processing (which indexes), then calls `GET /api/search` (k = 10). A passage is relevant when it contains the fact's sentence (comparison form), so the truth does not depend on chunk ids.
- Results: `docs/evaluation/results/2026-12-12-85fb2f4-retrieval-{lexical,hybrid}.json` (code at commit `85fb2f4`). Hybrid used `qwen3-embedding:0.6b` (Ollama 0.40.16, digest `ac6da0dfba84`), RRF k = 60, weights 1.0 / 1.0, chosen before the run and not tuned.

Reproduce (repo root; hybrid needs Ollama with the embedding model):
```sh
uv run --project backend python scripts/eval/gen_retrieval_dataset.py
uv run --project backend python scripts/eval/run_retrieval_eval.py --mode lexical
uv run --project backend python scripts/eval/run_retrieval_eval.py --mode hybrid
```

## Results: lexical / hybrid

Mostly one relevant passage per query, so Precision@5 is at most 0.2 by construction and is left out here (it is in the JSON).

| Group | n | Recall@1 | Recall@10 | MRR@10 | nDCG@10 |
|---|---|---|---|---|---|
| All | 156 | 0.840 / 0.744 | 0.923 / 0.923 | 0.900 / 0.842 | 0.905 / 0.863 |
| kind=cross_lingual | 12 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |
| kind=keyword | 72 | 0.931 / 0.847 | 1.000 / 1.000 | 0.986 / 0.938 | 0.989 / 0.952 |
| kind=question | 72 | 0.889 / 0.764 | 1.000 / 1.000 | 0.963 / 0.888 | 0.973 / 0.916 |
| lang=en | 62 | 0.758 / 0.661 | 0.806 / 0.806 | 0.798 / 0.739 | 0.800 / 0.756 |
| lang=gu | 46 | 0.891 / 0.761 | 1.000 / 1.000 | 0.964 / 0.895 | 0.971 / 0.920 |
| lang=hi | 48 | 0.896 / 0.833 | 1.000 / 1.000 | 0.969 / 0.925 | 0.977 / 0.944 |

- **Hybrid is not better on this set.** It is worse at rank 1 for keyword and question queries, and it does not rescue cross-lingual queries (English question, Hindi or Gujarati fact): 0/12 in the top 10 either way.
- Why, as far as measured: a separate probe (dense only, outside the app) ranked the right *document* in the top 10 for 9 of 12 cross-lingual queries. In the fused list, English chunks that match the query's words also get dense ranks and win under equal weights. Chunks hold several facts, which dilutes their vectors. Changing weights or chunking on this set would tune on the test data; any change must be checked on the M7 held-out set.
- **Decision:** `lexical` stays the default; `hybrid` is available when `SAARTHI_EMBEDDING_PROVIDER=ollama`, and responses say whether dense ranking was used.
- Same-language search is near ceiling (Recall@10 = 1.0) because queries reuse the facts' words. Gujarati words with attached suffixes (`બોઈલરનું`) only match when the query uses the same form.
- **Unanswerable questions** (18, keys not in the corpus): lexical search returned passages for all 18, because it ranks any word overlap. Search does not decide whether an answer exists; M6 Q&A must.

## Cost (this machine: Apple M5, 16 GB)

| | Lexical | Hybrid |
|---|---|---|
| Search latency p50 / p95 (s, through HTTP) | 0.0105 / 0.0126 | 0.0478 / 0.0533 |
| Upload to processed and indexed, per notice, p50 / p95 (s) | 0.4582 / 0.5717 | 0.4571 / 0.4745 |
| Embedding all chunks after upload (s) | — | 20.21 |
| Database size after the run (bytes) | 577536 | 720896 |
