"""Regression: scope review is bound to airport + verified original hash."""
import csv, hashlib, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import data_collector as dc
from archive_index import build_index, reviewed_document_scope
from catalog_index import reindex

URL='https://example.com/training.pdf'
BODY=b'%PDF-1.7 reviewed training price list'
DIGEST=hashlib.sha256(BODY).hexdigest()
SOURCE={'id':'VVO','scope':'test','hosts':['example.com'],'urls':[URL],
        'reviewed_document_scopes':{DIGEST:{'kind':'TRAINING_SERVICES',
        'document_number':'731','label':'Training','effective_from':'2026-11-02','reviewed_pages':[1,2,3,4]}}}

class ReviewedScopeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.folder=self.root/'VVO'
        self.fetch=patch.object(dc,'download',return_value=(BODY,URL,'application/pdf')).start()
        self.parser=patch.object(dc,'extract_pdf',return_value=([],[{'issue':'OCR_REQUIRED'}],[{'page':1}])).start()
        patch.object(dc.time,'sleep').start()
        self.addCleanup(patch.stopall)

    def test_exact_hash_is_archived_without_ocr_online_and_offline(self):
        for result in (dc.collect(SOURCE,self.root),dc.collect(SOURCE,self.root),dc.collect_offline(SOURCE,self.root)):
            self.assertEqual(result['records'],[])
            event=result['events'][0]
            self.assertEqual(event['document_scope_review']['status'],'OUT_OF_FLIGHT_SCOPE')
            self.assertEqual(event['issues'],[])
            self.assertNotIn('extraction_cache',event)
        self.parser.assert_not_called()
        self.assertEqual(self.fetch.call_count,2)
        self.assertEqual((self.folder/(DIGEST+'.pdf')).read_bytes(),BODY)
        entry=build_index([SOURCE],self.root)['versions'][0]
        self.assertEqual(entry['integrity'],'SHA256_OK')
        self.assertEqual(entry['document_scope_review']['document_number'],'731')
        self.assertFalse((self.folder/(DIGEST+'.parse-cache.json')).exists())

    def test_changed_bytes_and_other_airport_are_not_excluded(self):
        dc.collect(SOURCE,self.root)
        self.fetch.return_value=(BODY+b' revised',URL,'application/pdf')
        event=dc.collect(SOURCE,self.root)['events'][0]
        self.assertEqual(event['state'],'CHANGED')
        self.assertNotIn('document_scope_review',event)
        self.assertEqual(event['issues'],[{'issue':'OCR_REQUIRED'}])
        self.parser.assert_called_once()
        self.assertIsNone(reviewed_document_scope({'id':'LED'},DIGEST,'SHA256_OK'))
        self.assertIsNone(reviewed_document_scope(SOURCE,DIGEST,'HASH_MISMATCH'))

    def test_corrupted_original_is_never_classified_offline(self):
        dc.collect(SOURCE,self.root)
        (self.folder/(DIGEST+'.pdf')).write_bytes(b'changed')
        event=dc.collect_offline(SOURCE,self.root)['events'][0]
        self.assertEqual(event['state'],'ERROR')
        self.assertNotIn('document_scope_review',event)
        self.assertNotIn('document_scope_review',build_index([SOURCE],self.root)['versions'][0])

    def test_legacy_rows_are_removed_from_catalog_not_raw_evidence(self):
        dc.collect(SOURCE,self.root)
        raw=self.root/'candidates.csv'
        with raw.open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=dc.CANDIDATE_FIELDS,delimiter=';')
            w.writeheader()
            w.writerow({'airport':'VVO','sha256':DIGEST,'page':1,'row':1,'item':'1','label':'Сбор за безопасность','rate':'100','unit':'руб/т'})
        prior=raw.read_bytes()
        result=reindex(self.root,[SOURCE])
        self.assertEqual(result['rows'],0)
        self.assertEqual(result['excluded_scope_rows'],1)
        self.assertEqual(raw.read_bytes(),prior)

if __name__=='__main__':unittest.main()
