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
        with tempfile.TemporaryDirectory() as d, patch('data_collector.download',side_effect=fetch),patch('data_collector.time.sleep'),patch('data_collector.parse_document',return_value=([{'status':'REVIEW'}],[])):
            r=collect(source,Path(d)); self.assertEqual(len(r['records']),1); self.assertEqual(len(r['events']),4); self.assertEqual(r['coverage'],'NOT_CONFIRMED')
