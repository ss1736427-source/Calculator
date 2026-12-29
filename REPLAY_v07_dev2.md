# OFFLINE OCR replay — v0.7-dev2 (29.12.2026)

Source code commit: 1d12c41b02d605accd1e7d6fbb65d8bca8b2761a.

The supplied original archive was replayed offline with four isolated worker processes, Russian and English Tesseract models, 250 dpi. The batch ran on the dev2 OCR extraction implementation; final provenance-field and queue adjustments were covered by the final 41-test regression suite and real page test documented in VALIDATION_v07_dev2.md.

| Airport | PDF documents in examined scope | Previous candidates (no OCR) | With OCR |
|---|---:|---:|---:|
| SVO | 1 | 14 | 14 |
| LED | 7 | 919 | 919 |
| DME | 4 | 31 | 31 |
| VVO | 12 | 0 | 308 |
| Total | 24 | 964 | 1272 |

- Archive: 253 journal observations; 232 unique airport-scoped originals; 232 SHA-256 matches; 0 non-verified observations.
- Document-read errors: 0. OCR execution errors: 0.
- VVO OCR: 167 Russian-operator scope hints, 141 non-operator scope hints (not eligible for flight calculation).
- OCR rate kinds: 297 numeric, 6 formula/text, 4 missing, 1 percentage.
- Supported OCR tariff-grid pages: 26. 55 unreadable/merged item rows retained for review; 48 scanned pages had no supported tariff grid (which includes supplementary documents).
- 1,272/1,272 candidates REVIEW, calculable=False. Duplicate source row keys: 0.
- Run status PARTIAL, publication BLOCKED. The count proves extraction progress, not the accuracy or completeness of the tariff data. Windows execution and a live network traversal remain unverified.

The user's original files and raw CSV/evidence have not been published.
