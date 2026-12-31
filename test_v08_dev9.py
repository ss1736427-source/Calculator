"""Regression: every extracted row is bound to the exact saved evidence."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from catalog_index import reindex
from data_collector import collect, CANDIDATE_FIELDS, merge_candidates
from document_import import install_original, process_saved
from tariff_normalizer import enrich

SOURCE = {'id':'VVO', 'scope':'test', 'hosts':['example.test'],
          'urls':['https://example.test/tariffs.csv'], 'discovery':False}
URL = SOURCE['urls'][0]
DATA = ('№;Наименование услуг;Единица измерения;Ставка сбора без НДС руб.;Дата ввода\n'
        '1;Сбор за взлет-посадку;руб./т МВМ;100,00;01.01.2026\n'
        '2;Сбор за предоставление аэровокзала;руб./пасс.;200,00;01.01.2026\n').encode()

def read_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f, delimiter=';'))

def write_rows(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w=csv.DictWriter(f, fieldnames=rows[0].keys(), delimiter=';')
        w.writeheader(); w.writerows(rows)

class RowEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        result=install_original([SOURCE],self.root,'VVO',URL,'tariffs.csv',DATA,ocr=False)
        self.assertEqual(result['candidates'],2)
        self.digest=result['sha256']
        self.evidence=self.root/'VVO'/(self.digest+'.evidence.json')
        self.original=self.root/'VVO'/(self.digest+'.csv')
        self.candidates=self.root/'candidates.csv'
    def catalog(self):
        result=reindex(self.root,[SOURCE])
        return result, read_rows(self.root/'catalog.csv')
    def test_real_csv_import_and_unchanged_reindex(self):
        result, rows=self.catalog()
        self.assertEqual(result['row_evidence_status'],{'ROW_MATCH':2})
        self.assertTrue(all(r['status']=='REVIEW' and r['calculable']=='False' for r in rows))
        self.assertTrue(all(r['row_evidence_hash'] and r['evidence_status']=='EVIDENCE_MATCH' for r in rows))
        # URL and observation times are mutable provenance, not extracted values.
        raw=read_rows(self.candidates)
        raw[0]['observed_at']='2026-12-30'
        write_rows(self.candidates,raw)
        self.assertEqual(self.catalog()[0]['row_evidence_status'],{'ROW_MATCH':2})
    def test_rate_and_date_tampering_do_not_poison_other_rows(self):
        raw=read_rows(self.candidates)
        raw[0]['rate']='900'
        raw[0]['document_effective_hint']='2099-01-01'
        write_rows(self.candidates,raw)
        result, rows=self.catalog()
        self.assertEqual(result['row_evidence_status'],{'ROW_MISMATCH':1,'ROW_MATCH':1})
        self.assertEqual(rows[0]['evidence_status'],'EVIDENCE_ROW_MISMATCH')
        self.assertEqual(rows[1]['effective_from'],'2026-01-01')
        self.assertEqual(rows[1]['evidence_status'],'EVIDENCE_MATCH')
    def test_duplicate_row_conflict_and_journal_source(self):
        raw=read_rows(self.candidates)
        raw[0]['url']='https://unrelated.test/incorrect.csv'
        duplicate=dict(raw[0],rate='900')
        write_rows(self.candidates,[*raw,duplicate])
        result, rows=self.catalog()
        self.assertEqual(result['row_evidence_status'],{'DUPLICATE_ROW_CONFLICT':1,'ROW_MATCH':1})
        self.assertEqual(rows[0]['evidence_status'],'EVIDENCE_ROW_MISMATCH')
        self.assertEqual(rows[0]['url'],URL)
    def test_evidence_tampering_or_removed_manifest(self):
        saved=json.loads(self.evidence.read_text())
        fake=json.loads(self.evidence.read_text())
        fake['pages'][0]['rows'][1][3]='99999'
        self.evidence.write_text(json.dumps(fake))
        self.assertEqual(self.catalog()[0]['row_evidence_status'],{'EVIDENCE_CORRUPT':2})
        del saved['row_manifest']
        self.evidence.write_text(json.dumps(saved))
        self.assertEqual(self.catalog()[0]['row_evidence_status'],{'ROW_MISMATCH':2})
    def test_legacy_is_not_row_verified_then_replay_upgrades(self):
        saved=json.loads(self.evidence.read_text());del saved['row_manifest']
        self.evidence.write_text(json.dumps(saved))
        rows=read_rows(self.candidates)
        for r in rows:r['row_evidence_hash']=''
        write_rows(self.candidates,rows)
        self.assertEqual(self.catalog()[0]['row_evidence_status'],{'LEGACY_DOCUMENT_ONLY':2})
        process_saved([SOURCE],self.root,'VVO',self.digest,ocr=False)
        self.assertEqual(self.catalog()[0]['row_evidence_status'],{'ROW_MATCH':2})
    def test_corrupted_original_blocks_even_bound_rows(self):
        self.original.write_bytes(b'wrong')
        self.assertEqual(self.catalog()[0]['row_evidence_status'],{'UNAVAILABLE':2})
        self.assertTrue(all(r['evidence_status']!='EVIDENCE_MATCH' for r in self.catalog()[1]))
    def test_weak_replay_retains_prior_rows_and_evidence(self):
        before=self.evidence.read_bytes()
        with patch('data_collector.extract',return_value=([],[{'issue':'FORMAT_REVIEW'}],[])):
            process_saved([SOURCE],self.root,'VVO',self.digest,ocr=False)
        self.assertEqual(before,self.evidence.read_bytes())
        self.assertEqual(self.catalog()[0]['row_evidence_status'],{'ROW_MATCH':2})

class HtmlEvidenceTests(unittest.TestCase):
    def test_online_html_uses_same_binding(self):
        html=('<html><table><tr><th>№</th><th>Наименование услуг</th><th>Единица измерения</th>'
              '<th>Ставка сбора без НДС руб.</th></tr><tr><td>1</td><td>Сбор</td><td>руб./т МВМ</td>'
              '<td>100</td></tr></table></html>').encode()
        source={**SOURCE,'urls':['https://example.test/tariffs.html']}
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with patch('data_collector.download',return_value=(html,source['urls'][0],'text/html')),patch('data_collector.time.sleep'):
                result=collect(source,root,ocr=False)
            self.assertEqual(len(result['records']),1)
            merge_candidates(root/'candidates.csv',[enrich(r) for r in result['records']],CANDIDATE_FIELDS)
            self.assertEqual(reindex(root,[source])['row_evidence_status'],{'ROW_MATCH':1})

if __name__=='__main__':unittest.main()
