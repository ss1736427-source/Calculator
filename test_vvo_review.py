import csv
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vvo_review import review_state, save_review


class VVOReviewTests(unittest.TestCase):
    def test_confirmation_requires_matching_rate_and_exact_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            original=b'%PDF-fixture'
            sha=hashlib.sha256(original).hexdigest()
            (folder/'VVO').mkdir()
            pdf=folder/'VVO'/(sha+'.pdf')
            pdf.write_bytes(original)
            row={'airport':'VVO', 'page':'1', 'item':'1.1.3', 'catalog_id':'id', 'sha256':sha,
                 'extraction_method':'OCR_GRID', 'label':'Самолеты, взлетная масса свыше 12 тонн',
                 'source_integrity':'SHA256_OK', 'evidence_status':'EVIDENCE_MATCH', 'source_url_status':'ONLINE',
                 'document_consumer':'RUSSIAN_OPERATOR', 'archive_only':'False', 'service_code':'LANDING',
                 'unit_code':'MTOW_TONNE', 'unit':'руб/т м.в.м.', 'rate_raw':'514.00', 'vat':'EXCLUDED',
                 'rate_bbox':'[1,2,3,4]', 'row_bbox':'[0,2,5,4]', 'context':'Взлет-посадка'}
            target=folder/'catalog.csv'
            def write_catalog():
                with target.open('w',encoding='utf-8',newline='') as stream:
                    writer=csv.DictWriter(stream,fieldnames=row,delimiter=';')
                    writer.writeheader(); writer.writerow(row)
                return target.read_text(encoding='utf-8')
            with patch('vvo_review.PROFILES',{(sha,'1.1.3'):('LANDING','MTOW_TONNE','AIRPLANE_OVER_12')}):
                contents=write_catalog()
                offer,=review_state(folder,contents)
                request={'id':'id','action':'confirm','proof':offer['proof'],'rate':'514,00','checked':True}
                self.assertIsNone(offer['verified_at'])
                with self.assertRaises(ValueError):
                    save_review(folder,{**request,'rate':'541.00'})
                with self.assertRaises(ValueError):
                    save_review(folder,{**request,'checked':False})
                save_review(folder,request)
                self.assertTrue(review_state(folder,contents)[0]['verified_at'])
                row['label']+=' изменено'
                self.assertIsNone(review_state(folder,write_catalog())[0]['verified_at'])
                with self.assertRaises(ValueError):
                    save_review(folder,request)
                row['label']=offer['label']
                contents=write_catalog()
                save_review(folder,{**request,'action':'revoke'})
                self.assertIsNone(review_state(folder,contents)[0]['verified_at'])
                pdf.write_bytes(b'%PDF-other')
                self.assertEqual(review_state(folder,contents),[])

    def test_auto_confirmation_requires_current_bound_numeric_proof(self):
        from row_evidence import bind_rows, checksum, row_hash
        from tariff_normalizer import enrich
        from vvo_review import auto_confirmed
        import json
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);(folder/'VVO').mkdir()
            sha='a'*64
            row=enrich(dict(airport='VVO',sha256=sha,item='1.1.3',row='6',page='1',
                rate_raw='514.00',effective_date='2023-02-03',status='REVIEW',
                extraction_method='OCR_GRID',label='Самолеты, взлетная масса свыше 12 тонн',
                unit='руб/т м.в.м.'))
            row.update(row_evidence_status='ROW_MATCH',rate_check='MATCH',rate_item_check='MATCH',
                       rate_observed='514.00',effective_from='2026-08-11',effective_to='UNKNOWN')
            evidence={'sha256':sha,'pages':[{'page':1}]}
            evidence['row_manifest']=bind_rows([row],evidence['pages'])
            base=folder/'VVO'/sha
            base.with_suffix('.evidence.json').write_text(json.dumps(evidence))
            values={row_hash(row):dict(rate_check='MATCH',rate_item_check='MATCH',rate_observed='514.00')}
            cache=dict(manifest=evidence['row_manifest']['checksum'],signature='build',results=values,
                       checksum=checksum(values))
            base.with_suffix('.rate-check.json').write_text(json.dumps(cache))
            with patch('vvo_review.AIRPORT_532',sha):
                self.assertTrue(auto_confirmed(folder,row,('models','build')))
                for changed in (dict(rate_check='CONFLICT'),dict(rate_item_check=''),dict(rate_raw='541.00'),
                                dict(row='7'),dict(effective_from='2027-01-01'),dict(rate_observed='541.00')):
                    self.assertFalse(auto_confirmed(folder,{**row,**changed},('models','build')))
                self.assertFalse(auto_confirmed(folder,row,('models','newer-build')))
                cache['manifest']='stale'
                base.with_suffix('.rate-check.json').write_text(json.dumps(cache))
                self.assertFalse(auto_confirmed(folder,row,('models','build')))
