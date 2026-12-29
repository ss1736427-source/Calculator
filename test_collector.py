import unittest, tempfile, json, ssl
from urllib.error import URLError
from urllib.parse import urlsplit, unquote
from pathlib import Path
from unittest.mock import patch
from data_collector import extract_rows,pdf_links,parse_decimal,allowed,collect,download,normalize_url
class Tests(unittest.TestCase):
    def test_included(self):
        rows=[['№','Наименование сбора','Единица измерения','Величина сбора (без НДС)'],['1.','Взлёт-посадка','',''],['1.1.','Базовый','руб./т','845,36'],['1.1.1.','в т.ч. инвестиционная составляющая','руб./т','411,18']]
        r=extract_rows(rows,{},1,(0,0,10,10))
        self.assertEqual(len(r),2); self.assertEqual(r[1]['role'],'INCLUDED_COMPONENT'); self.assertEqual(r[0]['context'],'Взлёт-посадка'); self.assertEqual(r[0]['rate'],'845.36'); self.assertTrue(all(not x['calculable'] for x in r))
    def test_decimals(self):
        self.assertEqual(parse_decimal('1 234,50'),'1234.50'); self.assertIsNone(parse_decimal('по договору'))
    def test_links(self):
        self.assertEqual(pdf_links('<a href="/file.PDF">a</a><a href="https://bad.com/a.pdf">b</a>','https://example.com/', ['example.com']),['https://example.com/file.PDF'])
        self.assertFalse(allowed('http://example.com/a.pdf',['example.com']))
    def test_version_history(self):
        source={'id':'TEST','scope':'fixture','hosts':['example.com'],'urls':['https://example.com/']}
        with tempfile.TemporaryDirectory() as d, patch('data_collector.time.sleep'), patch('data_collector.download') as fetch:
            root=Path(d)
            fetch.return_value=(b'<html>v1</html>','https://example.com/','text/html')
            self.assertEqual(collect(source,root)['events'][0]['state'],'NEW')
            self.assertEqual(collect(source,root)['events'][0]['state'],'UNCHANGED')
            fetch.return_value=(b'<html>v2</html>','https://example.com/','text/html')
            self.assertEqual(collect(source,root)['events'][0]['state'],'CHANGED')
            self.assertEqual(len(json.loads((root/'TEST'/'versions.json').read_text())['https://example.com/']),2)
    def test_dme_unicode_links(self):
        raw='/img/2026/docs/DS/05/Стоимость аэропортовых сборов.pdf'
        u=pdf_links(f'<a href="{raw}">pdf</a>','https://business.dme.ru/',['business.dme.ru'])[0]
        self.assertTrue(u.isascii()); self.assertNotIn(' ',u)
        self.assertEqual(unquote(urlsplit(u).path),raw)
        self.assertEqual(normalize_url(u),u)
        self.assertEqual(normalize_url('https://example.com/a%20b.pdf?q=1&x=2#p'),'https://example.com/a%20b.pdf?q=1&x=2')
    def test_download_uses_encoded_url(self):
        with patch('data_collector._download_verified',return_value=(b'pdf','url','application/pdf')) as call:
            download('https://business.dme.ru/Тарифы на услуги.pdf',['business.dme.ru'])
            self.assertEqual(unquote(urlsplit(call.call_args.args[0]).path),'/Тарифы на услуги.pdf')
            self.assertTrue(call.call_args.args[0].isascii())
    def test_header_number_row(self):
        rows=[['№','Наименование сбора','Единица измерения','Величина сбора (без НДС)'],['1','2','3','4'],['1.','Сбор','руб./т','15,00']]
        r=extract_rows(rows,{},1,())
        self.assertEqual(len(r),1); self.assertEqual(r[0]['rate'],'15.00')
    def test_windows_verified_fallback(self):
        err=ssl.SSLCertVerificationError('issuer'); err.verify_code=20
        with patch('data_collector.ssl.create_default_context',return_value='default'), patch('data_collector.sys.platform','win32'), patch('data_collector._native_context',return_value='native') as native, patch('data_collector._download_verified',side_effect=[URLError(err),(b'pdf','url','application/pdf')]) as call:
            self.assertEqual(download('https://example.com/a.pdf',['example.com'])[0],b'pdf')
            native.assert_called_once(); self.assertEqual(call.call_args.args[2],'native')
    def test_no_fallback_for_expired_cert(self):
        err=ssl.SSLCertVerificationError('expired'); err.verify_code=10
        with patch('data_collector.ssl.create_default_context',return_value='default'), patch('data_collector.sys.platform','win32'), patch('data_collector._native_context') as native, patch('data_collector._download_verified',side_effect=URLError(err)):
            with self.assertRaises(URLError): download('https://example.com/a.pdf',['example.com'])
            native.assert_not_called()
    def test_failed_native_remains_blocked(self):
        err=ssl.SSLCertVerificationError('issuer'); err.verify_code=20
        with patch('data_collector.ssl.create_default_context',return_value='default'), patch('data_collector.sys.platform','win32'), patch('data_collector._native_context',return_value='native'), patch('data_collector._download_verified',side_effect=[URLError(err),URLError(err)]) as call:
            with self.assertRaisesRegex(RuntimeError,'native verified retry failed'): download('https://example.com/a.pdf',['example.com'])
            self.assertEqual(call.call_count,2)
    def test_dme_currency_date_and_conditions(self):
        from tariff_parser import extract_rows
        rows=[['№','Наименование услуги','Условия применения','Ед. измерения','Тариф без НДС','Валюта','Дата ввода тарифа','Примечание'],['1','Транспортная безопасность','международные рейсы','пассажир','10.10','USD','01.03.2025','условие']]
        r=extract_rows(rows,{},1,())[0]
        self.assertEqual((r['rate'],r['currency'],r['effective_date'],r['vat']),('10.10','USD','2025-03-01','EXCLUDED'))
        self.assertEqual(r['conditions'],'международные рейсы'); self.assertEqual(r['row_note'],'условие')
    def test_multipage_hierarchy_and_formula(self):
        from tariff_parser import header,row_candidates,compatible,same_geometry
        h=header(['№',None,None,'Наименование','Единица измерения','Размер сбора в руб. без НДС','Примечание'])
        trail={}
        first=row_candidates([['1','2','','Стоянка','','','']],h,trail,{},1,())
        self.assertEqual(first,[])
        continuation=[['1','2','1','сверх нормы','час','5% от сбора','условие'],['1','2','2','иной вариант','час','','']]
        self.assertTrue(compatible(continuation,h));self.assertTrue(same_geometry([1,2,3],[1,2,3]))
        r=row_candidates(continuation,h,trail,{},2,())
        self.assertEqual(r[0]['item'],'1.2.1');self.assertEqual(r[0]['context'],'Стоянка');self.assertEqual(r[0]['rate_kind'],'FORMULA_OR_TEXT');self.assertEqual(r[1]['rate_kind'],'MISSING');self.assertEqual(r[1]['rate'],'')
        self.assertFalse(compatible([['Область уборки','Параметры качества']],h));self.assertTrue(all(not x['calculable'] for x in r))
    def test_document_date_explicit(self):
        from tariff_parser import doc_date
        self.assertEqual(doc_date('дата ввода/date of introduction\n01.01.2027'),'2027-01-01')
        self.assertEqual(doc_date('вводится с 01 января 2026 года'),'2026-01-01')
        self.assertEqual(doc_date('протокол от 15.12.2026'),'UNKNOWN')
    def test_filter_only_configured_path(self):
        from data_collector import is_tariff_url
        source={'tariff_path_prefix':'/docs/files/pricelist/'}
        self.assertTrue(is_tariff_url(source,'https://pulkovoairport.ru/docs/files/pricelist/1070.PDF'))
        self.assertFalse(is_tariff_url(source,'https://pulkovoairport.ru/docs/files/agreement/form.pdf'))
    def test_bad_header(self): self.assertEqual(extract_rows([['not a table','123']],{},1,()),[])
if __name__=='__main__': unittest.main()
