# M6 acceptance record (2026-12-12)

**Scope:** grounded Q&A over indexed documents with code-validated citations, abstention, conflict reporting and the Ask page ([SECOND_HALF_PLAN.md](../SECOND_HALF_PLAN.md) M6). It was built as one PR (6.1 plus a fix commit) rather than the planned 6.1–6.5 split; the parts are the same.

**Data:** SYNTHETIC, NOT REVIEWED. **Built with** Claude Code under the owner's approvals; no formal PR reviews. **Gate:** `scripts/local_ci.sh` (GitHub Actions blocked by billing; see M5-ACCEPTANCE §1).

| AC | Status | Evidence |
|---|---|---|
| AC-6.1 an unsupplied passage id or a quote not in its passage never becomes a citation | PASS | `test_qa.py::test_invented_passage_and_quote_never_become_citations` (crafted output: unknown passage, invented quote, too-short quote, no citation), `test_injected_text_cannot_cite_outside_the_supplied_passages` |
| AC-6.2 every displayed citation resolves to a real block whose text at the stored span is the quote | PASS | `_assert_citations_resolve` in `test_valid_citations_answer_and_resolve_to_blocks` and the injection test; validity 78/78 in the real-model run |
| AC-6.3 empty retrieval → `insufficient_evidence` without calling the model | PASS | `test_empty_retrieval_abstains_without_calling_the_model` |
| AC-6.4 model down, timeout or malformed → `model_unavailable` / `failed` with passages, never an invented answer | PASS | `test_model_failures_never_invent_an_answer` (3 cases), `test_malformed_once_is_retried`, `test_provider_off_returns_passages_only` |
| AC-6.5 injection cannot add a citation outside the supplied passages or from an unselected document; results recorded honestly | PASS (code) / PARTIAL (model) | Code: the tests above, SECURITY T25. Model: 6/6 injection questions correct, no quote from an injected sentence. Only 6 questions, and the run's marker field was invalid (scorer bug, disclosed in [QA.md](../evaluation/QA.md)) |
| AC-6.6 genuine local model run recorded with name, digest, Ollama version and settings | PASS | [QA.md](../evaluation/QA.md), `results/2026-12-12-ff95d43-retrieval-qa.json` |

**Main finding:** citations are reliable (78/78), but a verified quote does not prove the claim. The model answered 7 of 18 unanswerable questions with real but irrelevant quotes. Abstention recall is 10/18, and cross-lingual questions all abstained (0/6). None of this was tuned on the set; M7 measures it on held-out data.

**Also delivered:** deletion removes Q&A rows (SECURITY T26, two tests); Ask page with numbered citations that open the page view at the highlighted block, plus "Not verified" and "Passages searched" sections (Vitest 3, Playwright `qa-ask.spec.ts` with axe).
