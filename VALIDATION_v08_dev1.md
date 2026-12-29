# BlueSky Calculator v0.8-dev1 — 29.12.2026

## Regression
- 49 Python regression tests PASS.
- 28 JavaScript engine tests PASS, including exact decimal arithmetic, edition boundary, unknown/same-day competing dates, expired edition, deleted service, duplicate services, route/category, source/evidence, OCR, archive, component and parking overlap guards.
- Standalone HTML contains byte-equivalent canonical engine; both scripts compile.
- Actual HTML script executed in a Node DOM test harness (not a rendered browser). Local HTTP GET / and /api/results returned deployed HTML and current catalog. Chromium launch was unavailable (browser executable missing); actual Windows UI is not confirmed.

## Supplied original archive
Re-indexed previously extracted local candidate CSV without re-downloading or repeating OCR:
- 1,272 rows; 1,272 linked raw originals' SHA-256 checks OK (row-level), 1,272 linked evidence records; 232 unique originals, 253 journal observations from prior validation.
- 65 rows carry explicit cross-document route/issuer/family/category series; 1,035 same-URL-only; 172 document-only. Unknown context is not silently merged.
- 20 exact comparable rate transitions. Historical-only replay (964 rows) also yields 20 transitions and no eligible flight calculation rows.

## Real catalog calculation checks
LED, item 1.1.1, MTOW 78 tonnes, RUB excluding VAT, manually confirmed alternative, **test only**.

| Flight date | Direction | Edition | Rate | Test line amount |
|---|---|---|---:|---:|
| 2026-12-29 | Saint Petersburg–Moscow | 1044-2026 | 686.50 | 53,547.00 |
| 2027-01-01 | Saint Petersburg–Moscow | 1067-2027 | 751.10 | 58,585.80 |
| 2026-12-29 | Other domestic | 1059-2026 | 482.00 | 37,596.00 |
| 2027-01-01 | International | 1068-2027 | 751.10 | 58,585.80 |

For each case exactly three alternative landing rows were proposed from the correct known document; no alternative was automatically chosen.
Synthetic demo: 620 × 78 + 315 × 78 = 72,930.00 RUB excluding VAT.
No live availability, liability, publication or current validity claim. All raw rows remain REVIEW, calculable=False. No user source documents or CSV are published.
