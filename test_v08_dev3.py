import csv, hashlib, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from data_collector import collect, collect_offline, allowed, normalize_url
from document_import import install_original, process_saved, validate_upload, get_source
from source_discovery import ranked_links

CONFIG=json.loads(Path(__file__).with_name('sources.json').read_text(encoding='utf-8'))
VVO=get_source(CONFIG,'VVO')
URL=VVO['manual_links'][0]['url']
DATA='№;Наименование;Единица измерения;Размер тарифа без НДС руб\n1;Взлет-посадка;т;620\n'.encode()
CSV_URL='https://aerovlad.ru/tariff.csv'
def rows(root):
    with (root/'catalog.csv').open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f,delimiter=';'))

class Dev3Tests(unittest.TestCase):
    def test_import_original_dedup_and_replay(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            first=install_original(CONFIG,root,'SVO','https://'+get_source(CONFIG,'SVO')['hosts'][0]+'/document.csv','test.csv',DATA,False)
            a=install_original(CONFIG,root,'VVO',CSV_URL,'Тариф.csv',DATA,False)
            self.assertEqual((a['candidates'],a['catalog_rows']),(1,2))
            self.assertTrue((root/'VVO'/(a['sha256']+'.csv')).is_file())
            self.assertEqual({r['airport'] for r in rows(root)},{'SVO','VVO'})
            self.assertTrue(all(r['acquisition']=='MANUAL_IMPORT' and r['source_integrity']=='SHA256_OK' for r in rows(root)))
            b=install_original(CONFIG,root,'VVO',CSV_URL,'Тариф.csv',DATA,False)
            self.assertEqual(b['catalog_rows'],2)
            self.assertEqual(len(json.loads((root/'VVO'/'versions.json').read_text())),1)
            c=process_saved(CONFIG,root,'VVO',a['sha256'],False)
            self.assertEqual(c['candidates'],1)
            self.assertEqual(collect_offline(VVO,root)['records'][0]['rate'],'620')
            with self.assertRaises(ValueError):process_saved(CONFIG,root,'VVO','../wrong',False)
    def test_manual_rejects_bad_source_and_file(self):
        for url,name,data in [('https://evil.example/tariff.pdf','x.pdf',b'%PDF-test'),('http://aerovlad.ru/tariff.pdf','x.pdf',b'%PDF-test'),(URL,'x.pdf',b'<html>Access denied</html>'),(URL,'x.exe',b'MZ'),(URL,'x.pdf',b'')]:
            with self.subTest(name=name,url=url),self.assertRaises(ValueError):validate_upload(VVO,url,name,data)
    def test_failed_ocr_is_visible_and_original_retained(self):
        import pymupdf
        doc=pymupdf.open();doc.new_page();data=doc.tobytes();doc.close()
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a=install_original(CONFIG,root,'VVO',URL,'scan.pdf',data,False)
            self.assertEqual(a['candidates'],0)
            self.assertEqual(a['issues'][0]['issue'],'OCR_REQUIRED')
            v=json.loads((root/'archive_index.json').read_text())['versions'][0]
            self.assertEqual(v['integrity'],'SHA256_OK')
            self.assertEqual(v['extraction']['issues'][0]['issue'],'OCR_REQUIRED')
    def test_online_url_revision_not_replaced_by_manual_observation(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'VVO';folder.mkdir()
            newer=DATA.replace(b'620',b'700');sha=hashlib.sha256(newer).hexdigest()
            (folder/(sha+'.csv')).write_bytes(newer)
            (folder/'versions.json').write_text(json.dumps({CSV_URL:[{'url':CSV_URL,'sha256':sha,'format':'.csv'}]}))
            a=install_original(CONFIG,root,'VVO',CSV_URL,'old.csv',DATA,False)
            r=rows(root)[0]
            self.assertEqual(r['archive_only'],'True')
            journal=json.loads((folder/'versions.json').read_text())
            self.assertEqual(journal[CSV_URL][0]['sha256'],sha)
    def test_vvo_targeted_seeds_and_queue_migration(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'VVO';folder.mkdir()
            noise='https://aerovlad.ru/media/old-procurement.pdf'
            (folder/'discovery_queue.json').write_text(json.dumps({'pending':{noise:1000}}))
            next_url='https://aerovlad.ru/media/tariff-2027.pdf'
            html=f'<a href="{next_url}">Прейскурант аэропортовых сборов</a><a href="/media/noise.pdf">Документы закупок</a>'
            def download(url,hosts):
                if url in [x['url'] for x in VVO['source_pages']]:return html.encode(),url,'text/html'
                return b'<html>Download blocked</html>',url,'text/html'
            with patch('data_collector.download',side_effect=download),patch('data_collector.time.sleep'):
                res=collect(VVO,root)
            checked={x['url'] for x in res['events']}
            self.assertTrue(set(VVO['urls']).issubset(checked));self.assertIn(next_url,checked);self.assertNotIn(noise,checked)
            self.assertTrue(any(x.get('error','').startswith('Expected document') for x in res['events']))
    def test_local_http_import_and_download_original(self):
        import http.client, threading, time
        from urllib.parse import urlencode
        import local_ui
        from http.server import ThreadingHTTPServer
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'sources.json').write_text(json.dumps(CONFIG),encoding='utf-8')
            with patch.object(local_ui,'ROOT',root):
                from collector_service import process_pending
                server=ThreadingHTTPServer(('127.0.0.1',0),local_ui.Handler)
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                def request(method,path,body=None,token=True):
                    c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
                    try:
                        c.request(method,path,body,{'X-Local-Token':local_ui.TOKEN} if token else {})
                        r=c.getresponse();return r.status,r.read()
                    finally:c.close()
                try:
                    code,b=request('GET','/api/results')
                    self.assertEqual(code,200);self.assertIn('ocr_status',json.loads(b)['report'])
                    path='/api/import?'+urlencode({'airport':'VVO','url':'','name':'tariff.csv'})
                    self.assertEqual(request('POST',path,DATA,False)[0],403)
                    self.assertEqual(request('POST',path,DATA)[0],202)
                    process_pending(local_ui.store(),root/'sources.json',root/'output')
                    for _ in range(100):
                        s=json.loads(request('GET','/api/status')[1])
                        if not s['running']:break
                        time.sleep(.02)
                    self.assertEqual(s['exit_code'],0,s)
                    self.assertEqual(s['document_action']['source_url_status'],'UNCONFIRMED')
                    code,b=request('GET','/api/results');self.assertEqual(code,200)
                    self.assertIn('MANUAL_IMPORT',json.loads(b)['csv'])
                    digest=hashlib.sha256(DATA).hexdigest()
                    self.assertEqual(request('GET','/api/original?airport=VVO&sha='+digest),(200,DATA))
                    self.assertEqual(request('POST','/api/replay?airport=VVO&sha='+digest,b'')[0],202)
                    process_pending(local_ui.store(),root/'sources.json',root/'output')
                    for _ in range(100):
                        s=json.loads(request('GET','/api/status')[1])
                        if not s['running']:break
                        time.sleep(.02)
                    self.assertEqual(s['exit_code'],0,s)
                    self.assertEqual(len(rows(root/'output')),1)
                finally:server.shutdown();server.server_close();thread.join()
    def test_weaker_replay_preserves_evidence(self):
        from data_collector import parse_document
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);path=folder/'test.pdf';path.write_bytes(b'%PDF-fixture');digest='a'*64
            old={'url':URL,'sha256':digest,'pages':[{'text':'Existing OCR evidence'}]}
            (folder/(digest+'.evidence.json')).write_text(json.dumps(old))
            with patch('data_collector.extract_pdf',return_value=([],[{'issue':'OCR_FAILED'}],[{'text':''}])):
                parse_document(path,VVO,URL,digest,folder,True)
            self.assertEqual(json.loads((folder/(digest+'.evidence.json')).read_text()),old)

