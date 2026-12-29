"""Regression: scoped ONLINE, conservative extraction cache, targeted discovery."""
import hashlib
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import data_collector as dc
import local_ui
from source_discovery import ranked_links

SOURCE = {'id':'VVO', 'scope':'test', 'hosts':['example.com'],
          'urls':['https://example.com/tariff.pdf'], 'discovery':False}
URL = SOURCE['urls'][0]
BODY = b'%PDF-1.7 fixture'
DIGEST = hashlib.sha256(BODY).hexdigest()

def extract(path,meta,**kwargs):
    return [{**meta,'status':'REVIEW','calculable':False,'rate':'100'}], [
        {'page':1,'issue':'OCR_GRID_REVIEW_REQUIRED'}], [{'page':1,'text':'test'}]

class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.folder=self.root/'VVO'
        self.fetch=patch.object(dc,'download',return_value=(BODY,URL,'application/pdf')).start()
        self.addCleanup(patch.stopall)
        patch.object(dc.time,'sleep').start()
        self.parser=patch.object(dc,'extract_pdf',side_effect=extract).start()
    def collect(self):
        return dc.collect(SOURCE,self.root)
    def test_repeat_verifies_download_but_skips_extraction(self):
        first=self.collect();second=self.collect()
        self.assertEqual(self.fetch.call_count,2)
        self.assertEqual(self.parser.call_count,1)
        self.assertEqual(first['events'][0]['extraction_cache'],'MISS')
        self.assertEqual(second['events'][0]['extraction_cache'],'HIT')
        self.assertEqual(second['events'][0]['state'],'UNCHANGED')
        self.assertEqual(first['records'],second['records'])
        self.assertFalse(second['records'][0]['calculable'])
        self.assertEqual(second['coverage'],'NOT_CONFIRMED')
    def test_changed_original_reparses_and_keeps_old_version(self):
        self.collect()
        self.fetch.return_value=(BODY+b' changed',URL,'application/pdf')
        res=self.collect()
        self.assertEqual(self.parser.call_count,2)
        self.assertEqual(res['events'][0]['state'],'CHANGED')
        self.assertEqual(res['events'][0]['extraction_cache'],'MISS')
        self.assertEqual(len(json.loads((self.folder/'versions.json').read_text())[URL]),2)
    def test_evidence_cache_and_fingerprint_damage_reparse(self):
        self.collect()
        for filename in (DIGEST+'.evidence.json',DIGEST+'.parse-cache.json',DIGEST+'.extraction.json'):
            (self.folder/filename).write_text('{}')
            self.assertEqual(self.collect()['events'][0]['extraction_cache'],'MISS')
        with patch('extraction_cache.fingerprint',return_value='new-signature'):
            self.assertEqual(self.collect()['events'][0]['extraction_cache'],'MISS')
        self.assertEqual(self.parser.call_count,5)
    def test_failed_ocr_is_never_cached(self):
        self.parser.side_effect=lambda p,m,**kw:([dict(m,status='REVIEW',calculable=False)], [{'issue':'OCR_FAILED'}], [{'page':1}])
        self.collect();self.collect()
        self.assertEqual(self.parser.call_count,2)
        self.assertFalse((self.folder/(DIGEST+'.parse-cache.json')).exists())
    def test_damaged_saved_original_repaired_from_verified_download(self):
        self.collect()
        original=self.folder/(DIGEST+'.pdf')
        original.write_bytes(b'bad')
        res=self.collect()
        self.assertEqual(original.read_bytes(),BODY)
        self.assertEqual(res['events'][0]['extraction_cache'],'HIT')
    def test_offline_explicit_reparses_and_online_failure_keeps_original_time(self):
        first=self.collect()
        self.fetch.side_effect=OSError('unavailable')
        second=self.collect()
        self.assertEqual(second['events'][0]['state'],'ERROR')
        self.assertEqual(second['events'][1]['state'],'LOCAL_REPLAY')
        self.assertEqual(second['events'][1]['extraction_cache'],'HIT')
        self.assertEqual(second['records'][0]['observed_at'],first['records'][0]['observed_at'])
        dc.collect_offline(SOURCE,self.root)
        self.assertEqual(self.parser.call_count,2)
    def test_dme_queue_migration_and_tariff_filter(self):
        source={**SOURCE,'id':'DME','urls':['https://example.com/'],'discovery':True,
                'max_pages':1,'queue_policy':'new','require_tariff_document_signal':True}
        folder=self.root/'DME';folder.mkdir()
        (folder/'discovery_queue.json').write_text(json.dumps({'policy':'old','pending':{'https://example.com/stale.pdf':45},'attempts':{}}))
        self.fetch.return_value=(b'<a href="/manual.pdf">Manual</a><a href="/tariff.pdf">Tariff</a>',source['urls'][0],'text/html')
        result=dc.collect(source,self.root)
        self.assertEqual(result['queue_remaining'],1)
        q=json.loads((folder/'discovery_queue.json').read_text())
        self.assertEqual(set(q['pending']),{'https://example.com/tariff.pdf'})

class ScopedJobTests(unittest.TestCase):
    def test_online_and_offline_pass_airport(self):
        with tempfile.TemporaryDirectory() as d,patch.object(local_ui,'ROOT',Path(d)),patch.object(local_ui,'state',{}),patch.object(local_ui.subprocess,'run') as sub:
            sub.return_value.returncode=0
            local_ui.run('online','VVO')
            self.assertEqual(sub.call_args.args[0][-2:],['--airport','VVO'])
            local_ui.run('offline','DME')
            self.assertEqual(sub.call_args.args[0][-3:],['--offline','--airport','DME'])
    def test_http_scope_and_job_state(self):
        called=threading.Event()
        with patch.object(local_ui,'sources',return_value=[SOURCE]),patch.object(local_ui,'state',{'running':False}),patch.object(local_ui,'run',side_effect=lambda *a:called.set()) as worker:
            server=ThreadingHTTPServer(('127.0.0.1',0),local_ui.Handler)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def request(method,path):
                c=HTTPConnection('127.0.0.1',server.server_port,timeout=5)
                try:
                    c.request(method,path,headers={'X-Local-Token':local_ui.TOKEN})
                    r=c.getresponse();return r.status,json.loads(r.read())
                finally:c.close()
            try:
                self.assertEqual(request('POST','/api/run/online?airport=UNKNOWN')[0],400)
                self.assertEqual(request('POST','/api/run/reindex?airport=VVO')[0],400)
                self.assertEqual(request('POST','/api/run/online?airport=VVO')[0],202)
                self.assertTrue(called.wait(2));worker.assert_called_once_with('online','VVO')
                status=request('GET','/api/status')[1]
                self.assertTrue(status['running'])
                self.assertEqual(status['airport'],'VVO')
                self.assertEqual(status['phase'],'TESTS')
                self.assertGreaterEqual(status['elapsed_seconds'],0)
                self.assertEqual(request('POST','/api/run/online')[0],409)
            finally:server.shutdown();server.server_close();thread.join()

if __name__=='__main__':unittest.main()
