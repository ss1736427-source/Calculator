"""Regression: manual import without URL, embedded OCR, and archived fallback."""
import json, hashlib, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from test_v08_dev3 import CONFIG, VVO, DATA, CSV_URL, rows
from document_import import install_original, process_saved
from data_collector import collect, collect_offline
from archive_index import build_index

class Dev4Tests(unittest.TestCase):
    def test_unlinked_then_linked_same_original(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            a=install_original(CONFIG,root,'VVO','','tariff.csv',DATA,False)
            self.assertEqual(a['source_url_status'],'UNCONFIRMED')
            self.assertEqual(rows(root)[0]['source_url_status'],'UNCONFIRMED')
            self.assertEqual(rows(root)[0]['url'],'')
            self.assertEqual(a['catalog_rows'],1)
            b=install_original(CONFIG,root,'VVO',CSV_URL,'tariff.csv',DATA,False)
            self.assertEqual(b['catalog_rows'],1)
            self.assertEqual(rows(root)[0]['source_url_status'],'DECLARED')
            self.assertEqual(rows(root)[0]['url'],CSV_URL)
            self.assertEqual(collect_offline(VVO,root)['records'][0]['url'],CSV_URL)
            self.assertEqual(len(list((root/'VVO').glob('*.csv'))),1)
    def test_unlinked_observation_does_not_revive_superseded_original(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'VVO';folder.mkdir()
            new=DATA.replace(b'620',b'700')
            a,b=hashlib.sha256(DATA).hexdigest(),hashlib.sha256(new).hexdigest()
            for digest,data in [(a,DATA),(b,new)]:(folder/(digest+'.csv')).write_bytes(data)
            (folder/'versions.json').write_text(json.dumps({CSV_URL:[
                {'sha256':a,'format':'.csv','url':CSV_URL},
                {'sha256':b,'format':'.csv','url':CSV_URL}]}))
            install_original(CONFIG,root,'VVO','','old.csv',DATA,False)
            self.assertEqual(rows(root)[0]['archive_only'],'True')
            self.assertTrue(all(not v['latest_for_url'] for v in build_index(CONFIG,root)['versions'] if v['sha256']==a))
    def test_online_failure_uses_verified_cache_not_new_observation(self):
        source={**VVO,'urls':[CSV_URL],'discovery':False,'document_pattern':None}
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'VVO';folder.mkdir()
            digest=hashlib.sha256(DATA).hexdigest()
            (folder/(digest+'.csv')).write_bytes(DATA)
            old={CSV_URL:[{'sha256':digest,'format':'.csv','url':CSV_URL,'observed_at':'2026-01-01'}]}
            (folder/'versions.json').write_text(json.dumps(old))
            with patch('data_collector.download',side_effect=OSError('network unavailable')),patch('data_collector.time.sleep'):
                res=collect(source,root,False)
            self.assertEqual([e['state'] for e in res['events']],['ERROR','LOCAL_REPLAY'])
            self.assertEqual(res['records'][0]['rate'],'620')
            self.assertEqual(res['records'][0]['observed_at'],'2026-01-01')
            self.assertEqual(json.loads((folder/'versions.json').read_text()),old)
    def test_vvo_moved_tariff_url_recovery_ignores_procurement(self):
        source={**VVO,'urls':[CSV_URL],'discovery':False,'recover_saved_tariffs':True}
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'VVO';folder.mkdir()
            prior='https://aerovlad.ru/media/Прейскурант-орд-797.csv'
            noise='https://aerovlad.ru/media/procurement.csv'
            entries={}
            for url,body in [(prior,DATA),(noise,DATA.replace(b'620',b'999'))]:
                digest=hashlib.sha256(body).hexdigest();(folder/(digest+'.csv')).write_bytes(body)
                entries[url]=[{'sha256':digest,'format':'.csv','url':url,'observed_at':'2026-01-01'}]
            (folder/'versions.json').write_text(json.dumps(entries))
            with patch('data_collector.download',side_effect=OSError('unavailable')),patch('data_collector.time.sleep'):
                res=collect(source,root,False)
            self.assertEqual([x['rate'] for x in res['records']],['620'])
            self.assertEqual(res['events'][-1]['fallback'],'ONLINE_FAILED_RECOVER_PRIOR_TARIFF_URL')
    def test_vvo_failed_rotated_uuid_recovered_even_when_other_tariff_downloaded(self):
        old_url='https://aerovlad.ru/media/old/Прейскурант-орд-797.csv'
        new_url='https://aerovlad.ru/media/new/%D0%9F%D1%80%D0%B5%D0%B9%D1%81%D0%BA%D1%83%D1%80%D0%B0%D0%BD%D1%82-%D0%BE%D1%80%D0%B4-797.csv'
        source={**VVO,'urls':[CSV_URL,new_url],'discovery':False,'recover_saved_tariffs':True}
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'VVO';folder.mkdir()
            digest=hashlib.sha256(DATA).hexdigest();(folder/(digest+'.csv')).write_bytes(DATA)
            (folder/'versions.json').write_text(json.dumps({old_url:[{'sha256':digest,'format':'.csv','url':old_url}]}))
            def dl(url,hosts):
                if url==new_url:raise OSError('new UUID unavailable')
                return DATA.replace(b'620',b'700'),url,'text/csv'
            with patch('data_collector.download',side_effect=dl),patch('data_collector.time.sleep'):
                res=collect(source,root,False)
            self.assertEqual({x['rate'] for x in res['records']},{'620','700'})
            self.assertEqual(res['events'][-1]['fallback'],'ONLINE_FAILED_RECOVER_PRIOR_DOCUMENT_NAME')
    def test_embedded_without_cli(self):
        from ocr_support import locate_tessdata, status, embedded_ready
        from scan_table import read_words
        from PIL import Image,ImageDraw,ImageFont
        lang=locate_tessdata()
        if not lang or not embedded_ready(lang):self.skipTest('OCR models unavailable in source checkout')
        img=Image.new('RGB',(480,120),'white')
        ImageDraw.Draw(img).text((20,25),'ABC 123',font=ImageFont.load_default(size=38),fill='black')
        with patch('scan_table.locate_tesseract',return_value=None):
            self.assertEqual(status()['backend'],'PYMUPDF_TESSERACT')
            words=read_words(img,lang)
        self.assertTrue(words)
        self.assertTrue(all(w['confidence'] is None and w['backend']=='PYMUPDF_TESSERACT' for w in words))
    def test_external_failure_falls_back(self):
        from scan_table import read_words
        from PIL import Image
        sentinel=[{'text':'OCR','confidence':None}]
        with patch('scan_table.locate_tesseract',return_value='fake'),patch('scan_table.read_words_external',side_effect=OSError('missing executable')),patch('scan_table.read_words_embedded',return_value=sentinel):
            self.assertEqual(read_words(Image.new('RGB',(100,100)), 'models'),sentinel)
