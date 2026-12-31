import unittest, tempfile
from pathlib import Path
from unittest.mock import patch
from data_collector import collect, allowed, normalize_url
from source_discovery import discover
class DiscoveryTests(unittest.TestCase):
    def test_relevant_and_safe(self):
        html='<a href="/business">Тарифы</a><a href="https://evil.test/charges">charges</a><a href="/news">News</a><a href="/rates#x">Airport charges</a>'
        self.assertEqual(discover(html,'https://example.com/',['example.com'],allowed,normalize_url),['https://example.com/business','https://example.com/rates'])
    def test_cascade(self):
        source={'id':'TEST','scope':'test','hosts':['example.com'],'urls':['https://example.com/'],'discovery':True,'max_pages':5}
        pages={'https://example.com/':b'<a href="/partners">Airlines</a>','https://example.com/partners':b'<a href="/charges">Charges</a>','https://example.com/charges':b'<a href="/tariff.pdf">Tariff</a>'}
        def fetch(url,hosts): return (pages[url],url,'text/html') if url in pages else (b'%PDF-test',url,'application/pdf')
        with tempfile.TemporaryDirectory() as d, patch('data_collector.download',side_effect=fetch),patch('data_collector.time.sleep'),patch('data_collector.extract_pdf',return_value=([{'status':'REVIEW'}],[],[{'page':1,'text':'test'}])):
            r=collect(source,Path(d)); self.assertEqual(len(r['records']),1); self.assertEqual(len(r['events']),4); self.assertEqual(r['coverage'],'NOT_CONFIRMED')
    def test_priority_and_resume(self):
        import json
        root_page='https://example.com/'
        source={'id':'TEST','scope':'test','hosts':['example.com'],'urls':[root_page],'discovery':True,'max_pages':2}
        page=b'<a href="/news/charges.pdf">charges</a><a href="/generic.pdf">Manual</a><a href="/z-tariff.pdf">Tariff</a><a href="/a-tariff.pdf">Tariff</a>'
        def fetch(url,hosts):return (page,url,'text/html') if url==root_page else (b'%PDF-test',url,'application/pdf')
        with tempfile.TemporaryDirectory() as d,patch('data_collector.download',side_effect=fetch),patch('data_collector.time.sleep'),patch('data_collector.parse_document',return_value=([],[])):
            root=Path(d); first=collect(source,root); second=collect(source,root)
            self.assertEqual(first['events'][1]['url'],'https://example.com/a-tariff.pdf')
            self.assertEqual(second['events'][1]['url'],'https://example.com/z-tariff.pdf')
            q=json.loads((root/'TEST'/'discovery_queue.json').read_text())
            self.assertNotIn('https://example.com/news/charges.pdf',q['pending'])
            self.assertIn('https://example.com/generic.pdf',q['pending'])
            self.assertEqual(len([v for v in q['attempts'] if 'news' in v]),0)
    def test_failed_url_is_deferred(self):
        source={'id':'TEST','scope':'test','hosts':['example.com'],'urls':['https://example.com/'],'discovery':True,'max_pages':5}
        def fetch(url,hosts):
            if url.endswith('.pdf'):raise OSError('Temporary failure')
            return b'<a href="/charge.pdf">Tariff</a>',url,'text/html'
        with tempfile.TemporaryDirectory() as d,patch('data_collector.download',side_effect=fetch),patch('data_collector.time.sleep'):
            r=collect(source,Path(d));self.assertEqual(len(r['events']),2)
            self.assertEqual(r['queue_remaining'],1)
