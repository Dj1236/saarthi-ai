# Completion report: Saarthi AI second half and v1.0.0 (2026-12-13)

## Delivered
| Item | Where | State |
|---|---|---|
| Second-half audit and plan | `docs/SECOND_HALF_AUDIT.md`, `docs/SECOND_HALF_PLAN.md` | Approved (G-1–G-8) |
| M5 indexing, lexical and hybrid search | PRs #38–#42, `acceptance/M5-ACCEPTANCE.md` | Done |
| M6 grounded Q&A with code-validated citations | PR #43, `acceptance/M6-ACCEPTANCE.md` | Done |
| M7 held-out evaluation; security, reliability, cost and accessibility reports | PR #44, `acceptance/M7-ACCEPTANCE.md`, `evaluation/HELDOUT.md` | Done; AC-7.5 partial (below) |
| M8 release docs, offline gate, licence | PRs #45–#47, `RELEASE-NOTES.md`, `acceptance/m8-offline-2026-12-13-5491fb7.log` | Done |
| Interview preparation (65 questions) | `docs/INTERVIEW_PREPARATION.md` | Done |
| Tag `v1.0.0` | `6232572`, pushed | Done; `first-half-final` unchanged |
| Licence | `LICENSE-MIT`, `LICENSE-APACHE` (MIT OR Apache-2.0), added after the tag | Done |
| Repository visibility | public (owner decision, 2026-12-13) | Done |
| Learning video (49.5 min, 1920×1080, H.264, 30 fps, AAC) | `video-learning/` (git-excluded; local only) | Done, verified by ffprobe, loudness, full decode, sampled frames |

## Final gates
- Local CI (`scripts/local_ci.sh`, fresh clone, 5 jobs) on the last change: backend 790 passed / 2 skipped (Linux-only), Vitest 35, Playwright 11, licence policy pass.
- Offline gate (NFR-2) under a no-network sandbox: 7/7 pass.
- Secret scan (gitleaks, 98 commits) before going public: no leaks.

## Key results (SYNTHETIC, NOT REVIEWED)
- Retrieval, held-out: lexical Recall@1 0.840 [0.774, 0.889], Recall@10 0.923; hybrid Recall@1 0.712. Lexical is the default.
- Grounded Q&A, held-out: correct 49/59 = 0.831 [0.715, 0.905]; citation validity 82/82; abstention 12/18; conflicts 4/6; cross-lingual 0/6.

## Open, and why
| Item | Why open |
|---|---|
| Screen-reader test (AC-7.5) | Needs a person using assistive technology; not something automated tests can honestly replace. Released with the limit stated. |
| GitHub Actions | Blocked by account billing; every merge was gated on the local CI mirror instead. |
| Human review of the evaluation data | No reviewer; all numbers are on generated data. |
| Cross-lingual retrieval and Q&A | Scores 0; needs a new retrieval approach (and any new model needs approval). |
| A verified quote does not prove the claim | 5 unanswerable questions were answered with real but irrelevant quotes; an entailment check is untested. |
| Video listened to end to end | Verified by measurement and sampled frames only. |
| Video backup | Lives only on the owner's machine (`video-learning/`, git-excluded). |
| Authentication, multi-user | Out of scope for v1 (single local user). |
