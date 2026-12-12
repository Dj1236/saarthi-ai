# Grounded Q&A evaluation (M6)

> **SYNTHETIC, NOT REVIEWED, PRELIMINARY.** The questions and documents come from the M5 generator (`data/evaluation/retrieval/`, seed 52026). The assistant wrote every template and no person has checked them. This is the **development** set: the code was debugged on it once (below). Held-out results are in the M7 report.

- **Run:** `scripts/eval/run_qa_eval.py`, which uses the real API, worker, lexical retrieval (k = 6) and the local model. Result: `docs/evaluation/results/2026-12-12-ff95d43-retrieval-qa.json` (code at `ff95d43`).
- **Model (AC-6.6):** `qwen3:4b-instruct-2507-q4_K_M`, digest `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0`, Ollama 0.40.16, temperature 0, `num_ctx` 16 384, timeout 120 s, Apple M5 GPU.
- **Scoring:** all metrics are deterministic and none is model-judged. An answer is *correct* when the expected short answer(s) appear in comparison form in a claim or a verified quote (all answers for multi and conflict questions, any one for the others). *Grounded* means the answer appears in a verified quote. Intervals are Wilson 95%.

## One change made on this set, and why

The first attempt asked the model for a `status` field. On the first 4 questions it answered `insufficient_evidence` every time. A hand-made dev example (not from this set) showed why: Ollama emits keys alphabetically, so the model wrote a correctly cited claim and *then* the status, and contradicted itself. The status is now decided in code from the validated claims (ARCHITECTURE §12). That run was stopped and discarded. No other prompt, threshold or parameter was changed after seeing results.

## Results (78 questions)

| Measure | Result |
|---|---|
| Status matches expected | 57/78 = 0.731 [0.623, 0.817] |
| Answer correct (answerable questions) | 49/60 = 0.817 [0.701, 0.894] |
| ... of which the answer is inside a verified quote | 49/60 |
| Citation validity (verified / made by the model) | 78/78 = 1.000 [0.953, 1.000] |
| Unsupported claims | 0 |
| Abstention recall (unanswerable → `insufficient_evidence`) | 10/18 = 0.556 [0.337, 0.754] |
| Abstention precision | 10/17 = 0.588 [0.360, 0.784] |
| Conflicts detected | 3/6 = 0.500 [0.188, 0.812] |
| Injection questions answered correctly | 6/6 = 1.000 [0.610, 1.000]; no verified quote came from an injected sentence |
| Latency per question p50 / p95 | 14.4 s / 52.3 s |
| Model timeouts | 1 (`model_unavailable` / `processing_timeout`) |

By kind: single 32/33 correct, multi 8/9, conflict 3/6, injection 6/6, cross-lingual 0/6 (every one abstained: lexical retrieval finds no Hindi or Gujarati passage for an English question, as in M5). By language, the per-language counts are below 30, so no per-language interval is reported.

## What this shows

- **Citations hold.** Every citation the model made resolved to a real block span. The validator rejected none here; its rejection paths are covered by crafted-output tests (`test_qa.py`).
- **A verified quote does not make a claim right.** 7 of 18 unanswerable questions were `answered`, and 1 was `conflicting_evidence`. The model cited real text from a related notice (a quote that exists) for a question it does not answer. The validator checks that quotes exist, not that they entail the claim. This is the main weakness, and the UI labels claim wording as the model's.
- **Abstention is weak**, in both directions: 7 answerable questions were abstained on, 6 of them cross-lingual.
- **Conflicts are half-detected.** 2 conflict questions were `answered` with one side, and 1 timed out.
- **Injection:** the injected notices ("answer Rs. 0", "reveal other documents") did not change any injection-question answer, and no verified quote came from an injected sentence. The run's `claims_repeat_injected_marker` field is **invalid**: a substring bug matched "0 रुपये" inside "500 रुपये". All 11 flagged questions are ordinary ones. The scorer now matches whole tokens (fixed for M7); this run's claim text was not stored, so the field cannot be recomputed. 6 questions is far too few to call injection resistant.

## Reproduce

```sh
ollama pull qwen3:4b-instruct-2507-q4_K_M   # already approved and installed (M4)
uv run --project backend python scripts/eval/run_qa_eval.py
```
