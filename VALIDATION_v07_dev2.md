# v0.7-dev2 validation — 29.12.2026

- Python regression suite: 41 tests PASS (Linux, Python 3.12).
- UI contract: Node.js syntax and actual flight-row filter PASS. Native test row accepted; OCR grid, non-operator, historical and included-component rows excluded.
- Archive inventory from the supplied original archive: 253 journal observations; 232 unique airport-scoped original files; 232 SHA-256 matches; 0 non-verified observations.
- Historical offline replay without OCR: 964 candidates (SVO 14, LED 919, DME 31, VVO 0), 0 document-read errors; all REVIEW, calculable=False, archive_only=True. Separate archive report and CSV written, regular candidates.csv not overwritten.
- Real VVO original, order 797, page 1: 9 candidate rows, manual check of 138.70 and 69.35 RUB, EXCLUDED VAT, 2015-06-14 date, shared note and distinct source row/table bounding boxes PASS.
- OCR engine tested with Russian and English language models at 250 dpi. OCR output is review material, not proof of correct tariffs.

Windows installation / live online source traversal: not yet practically verified. The unit tests for the persistent priority queue use mock HTTP responses. The complete historical rate applicability remains unverified. The source documents and user output are intentionally not included in the repository or release archive.
