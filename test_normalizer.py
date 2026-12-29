import unittest
from datetime import date
from tariff_normalizer import enrich
class NormalizerTests(unittest.TestCase):
    def test_future_hint(self):
        r=enrich(dict(label='Сбор за взлет-посадку',unit='руб./т МВМ',effective_date='UNKNOWN',document_effective_hint='2027-01-01',calculable=False),date(2026,12,28))
        self.assertEqual((r['service_code_hint'],r['unit_code_hint'],r['date_basis'],r['date_state']),('LANDING','MTOW_TONNE','DOCUMENT_HINT','FUTURE')); self.assertFalse(r['calculable'])
    def test_explicit_priority(self):
        r=enrich(dict(effective_date='2025-01-01',document_effective_hint='2027-01-01'),date(2026,12,28)); self.assertEqual(r['date_basis'],'ROW_EXPLICIT'); self.assertEqual(r['date_state'],'START_REACHED_END_UNKNOWN')
    def test_ambiguous(self):
        self.assertEqual(enrich(dict(label='Стоянка и взлет-посадка'))['service_code_hint'],'UNKNOWN')
    def test_ocr_units_are_review_hints(self):
        r=dict(label='Сбор за взлёт-посадку',unit='руб/т M.B.M.',extraction_method='OCR_GRID',calculable=False)
        normalized=enrich(r)
        self.assertEqual(normalized['unit_code_hint'],'MTOW_TONNE')
        self.assertFalse(normalized['calculable'])
        self.assertEqual(enrich({**r,'unit':'% в час от сбора за взлёт-посадку'})['unit_code_hint'],'PERCENT')
        self.assertEqual(enrich({**r,'extraction_method':'PDF_TEXT'})['unit_code_hint'],'UNKNOWN')
