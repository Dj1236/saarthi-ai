# Accessibility report (M7)

**This is not a compliance claim, and it is not a user study.** It records what automated tools and scripted keyboard tests check.

| Check | Scope | Evidence | Result |
|---|---|---|---|
| axe-core, serious and critical violations | Dashboard, Documents, document detail (pages, entities, search index), extraction workspace, schemas, Search, Ask (before and after an answer) | `frontend/tests/e2e/*.spec.ts` (`expectNoSeriousAxeViolations`) | none in the last local CI run |
| Keyboard only | Search: type, submit with Enter, open a result with Enter. Ask: type, Tab to Ask, Enter, focus the passages disclosure | `frontend/tests/e2e/keyboard.spec.ts` | pass |
| Keyboard review flow | Extraction workspace: select a field, accept or reject with the keyboard | `extraction.spec.ts` | pass |
| Language tagging | Block text, search passages, citation quotes and Q&A passages carry `lang` (never `und`) | `DocumentDetail.test.tsx`, `Search.test.tsx`, `Ask.test.tsx` | pass |
| Live status | Run status and Q&A status are announced (`aria-live` / `role="status"`) | component tests | pass |
| Text, not colour alone | Status pills, index state and Q&A status are written in words | component tests | pass |

**Not done**
- **No screen-reader pass.** The plan proposed a VoiceOver pass by the assistant. It was not done: the assistant cannot listen to VoiceOver output, so any report of it would be invented. A real screen-reader user should test the Ask and extraction flows before any accessibility claim is made.
- No colour-contrast review beyond axe's automated contrast rule; no zoom or reflow test at 400%; no mobile layout review.
