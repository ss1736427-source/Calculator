"""No network in ordinary regression tests. Real source check: verify_international.py."""
import csv
from datetime import datetime
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from data_collector import collect, collect_offline, merge_candidates, CANDIDATE_FIELDS
from catalog_index import reindex
from document_import import install_original
from international_tariffs import price, exact_date, extract_profile
from tariff_normalizer import enrich

ROOT = Path(__file__).parent
SOURCES = json.loads((ROOT/'sources_international.json').read_text(encoding='utf-8'))
BASE = {'id':'ZZZ','scope':'test','hosts':['example.org'],'urls':['https://example.org/rates']}
HEAD = ['service','unit','rate','currency','effective_from','vat','conditions']
LINE = ['Aircraft landing','per tonne MTOW','12.50','EUR','2026-07-01','excluded','minimum 25 EUR']


def source(code):
    return next(s for s in SOURCES if s['id']==code)


def table(header, rows):
    return ('<table>'+''.join('<tr>'+''.join('<td>'+s+'</td>' for s in r)+'</tr>' for r in [header,*rows])+'</table>')


def sample_html():
    return ('<html><title>Goulburn Airport</title><body>'
            '<a href="/irrelevant.pdf">Charges</a>'
            '<table><caption>Schedule of charges Effective 1 July 2026</caption>'
            '<tr><th>Charge</th><th>Ex GST</th><th>Incl GST</th></tr>'
            '<tr><td>Landing, per tonne MTOW</td><td>$12.00</td><td>$13.20</td></tr>'
            '</table></body></html>').encode()


class International(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)

    def verify_format(self, suffix, data, expected='12.50'):
        url=BASE['urls'][0]+suffix
        with patch('data_collector.download',return_value=(data,url,'application/octet-stream')),patch('data_collector.time.sleep'):
            result=collect({**BASE,'urls':[url]},self.root)
        self.assertEqual(len(result['records']),1,result['events'])
        rows=collect_offline(BASE,self.root)['records']
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['row_evidence_hash'],result['records'][0]['row_evidence_hash'])
        merge_candidates(self.root/'candidates.csv',[enrich(r) for r in rows],CANDIDATE_FIELDS)
        info=reindex(self.root,[BASE])
        self.assertEqual(info['row_evidence_status'],{'ROW_MATCH':1})
        with (self.root/'catalog.csv').open(encoding='utf-8-sig',newline='') as f:
            row=next(csv.DictReader(f,delimiter=';'))
        self.assertEqual((row['rate'],row['unit'],row['currency'],row['effective_from'],row['vat']),
                         (expected,LINE[1],'EUR',LINE[4],'EXCLUDED'))
        self.assertEqual((row['status'],row['calculable'],row['conditions']),('REVIEW','False',LINE[-1]))
        self.assertEqual(row['extraction_method'],'INTL_TABLE')

    def test_csv(self):
        self.verify_format('.csv',(';'.join(HEAD)+'\n'+';'.join(LINE)).replace('12.50','12,50').encode('utf-8-sig'))

    def test_tsv(self):
        self.verify_format('.tsv',('\t'.join(HEAD)+'\n'+'\t'.join(LINE)).encode('utf-16'))

    def test_html(self):
        self.verify_format('.html',table(HEAD,[LINE]).encode())

    def test_flat_json(self):
        self.verify_format('.json',json.dumps({'tariffs':[dict(zip(HEAD,LINE))]}).encode())

    def test_flat_xml(self):
        t=ET.Element('tariffs');r=ET.SubElement(t,'tariff')
        for k,v in zip(HEAD,LINE):ET.SubElement(r,k).text=v
        self.verify_format('.xml',ET.tostring(t))

    def test_xlsx_real_excel_date(self):
        import openpyxl
        w=openpyxl.Workbook();w.active.append(HEAD)
        cells=LINE.copy();cells[4]=datetime(2026,7,1);w.active.append(cells)
        b=io.BytesIO();w.save(b);self.verify_format('.xlsx',b.getvalue())

    def test_xls(self):
        try:import xlwt
        except ImportError:self.skipTest('Optional XLS fixture writer: xlwt')
        w=xlwt.Workbook();sheet=w.add_sheet('fees')
        for i,row in enumerate([HEAD,LINE]):
            for j,value in enumerate(row):sheet.write(i,j,value)
        b=io.BytesIO();w.save(b);self.verify_format('.xls',b.getvalue())

    def test_docx(self):
        from docx import Document
        doc=Document();t=doc.add_table(rows=2,cols=len(HEAD))
        for tr,values in zip(t.rows,[HEAD,LINE]):
            for c,v in zip(tr.cells,values):c.text=v
        b=io.BytesIO();doc.save(b);self.verify_format('.docx',b.getvalue())

    def odf(self,ext):
        from importlib.util import find_spec
        if find_spec('odf') is None:
            from odf_fixture import make_odf
            return self.verify_format(ext,make_odf(ext,[HEAD,LINE]))
        from odf.opendocument import OpenDocumentText, OpenDocumentSpreadsheet
        from odf.table import Table, TableRow, TableCell
        from odf.text import P
        doc=OpenDocumentText() if ext=='.odt' else OpenDocumentSpreadsheet()
        tab=Table(name='Charges')
        (doc.text if ext=='.odt' else doc.spreadsheet).addElement(tab)
        for values in [HEAD,LINE]:
            r=TableRow();tab.addElement(r)
            for value in values:
                c=TableCell();c.addElement(P(text=value));r.addElement(c)
        b=io.BytesIO();doc.save(b);self.verify_format(ext,b.getvalue())

    def test_ods(self):self.odf('.ods')
    def test_odt(self):self.odf('.odt')

    def test_reject_ambiguous_values(self):
        for raw in ('1,234','1.234','2 - 4','POA','5%','1.2.3','-','free','=20+3','USD 21','1,0,50'):
            self.assertIsNone(price(raw,'EUR'),raw)
        self.assertIsNone(price('$2.00'))
        self.assertEqual(price('1.234,56 EUR'),('1234.56','EUR'))
        self.assertEqual(price('€1,234.56'),('1234.56','EUR'))
        self.assertEqual(price('£0.00'),('0.00','GBP'))
        self.assertEqual(exact_date('01/02/2026'),'UNKNOWN')
        self.assertEqual(exact_date('31 February 2026'),'UNKNOWN')
        self.assertEqual(exact_date('1st July 2026'),'2026-07-01')

    def test_schema_errors_do_not_become_tariffs(self):
        for data in [b'[{"service":"Aircraft landing","rate":"100","rate":"5","unit":"per landing","currency":"EUR"}]',
                     b'[{"service":"Aircraft landing","rate":"100","unit":"per landing","currency":"EUR","extra":{"foo":5}}]',
                     b'[{"service":"Aircraft landing","rate":"100","unit":"per landing","currency":"EUR","minimum":"40"}]',
                     b'[{"service":"Car parking","unit":"per hour","rate":"100","currency":"EUR"}]']:
            r=install_original([BASE],self.root,'ZZZ','','test.json',data,ocr=False)
            self.assertEqual(r['candidates'],0)
            self.assertTrue(r['issues'])

    def test_dual_tax_and_direct_only_with_fallback(self):
        src=source('GUL');url=src['urls'][0]
        with patch('data_collector.download',return_value=(sample_html(),url,'text/html')),patch('data_collector.time.sleep'):
            result=collect(src,self.root)
        self.assertEqual(result['queue_remaining'],0)
        self.assertEqual([(r['rate'],r['currency'],r['vat']) for r in result['records']],
                         [('12.00','AUD','GST_EXCLUDED'),('13.20','AUD','GST_INCLUDED')])
        self.assertEqual(len({r['item'] for r in result['records']}),2)
        with patch('data_collector.download',side_effect=OSError('offline')),patch('data_collector.time.sleep'):
            second=collect(src,self.root)
        self.assertEqual(second['events'][0]['state'],'ERROR')
        self.assertEqual(second['events'][1]['fallback'],'ONLINE_FAILED_USE_SAVED_ORIGINAL')
        self.assertEqual(second['records'][0]['observed_at'],result['records'][0]['observed_at'])

    def test_wrong_airport_and_drift(self):
        p=self.root/'a.html';p.write_bytes(sample_html())
        self.assertFalse(extract_profile(p,{'airport':'SKL'})[0])
        p.write_bytes(sample_html().replace(b'Ex GST',b'Incl GST'))
        r,issues,_=extract_profile(p,{'airport':'GUL'})
        self.assertFalse(r);self.assertEqual(issues[0]['issue'],'INTL_LAYOUT_CHANGED')

    def test_weight_rowspan_but_never_price_span(self):
        data=('<html><title>Oamaru Airport Landing fees</title><table><tr><th>Type</th>'
              '<th>Weight Category (kgs)</th><th>2026/2027 Charges (GST inclusive)</th></tr>'
              '<tr><td rowspan="2">Maximum take-off weight</td><td>0 – 600</td><td>$10</td></tr>'
              '<tr><td>601 – 1000</td><td>$20</td></tr></table></html>').encode()
        p=self.root/'test.html';p.write_bytes(data)
        rows,_,_=extract_profile(p,{'airport':'OAM'})
        self.assertEqual(len(rows),2);self.assertIn('601',rows[1]['label'])
        self.assertTrue(all(r['document_effective_hint']=='UNKNOWN' for r in rows))
        p.write_bytes(data.replace(b'<td>$10',b'<td rowspan="2">$10'))
        self.assertFalse(extract_profile(p,{'airport':'OAM'})[0])

    def test_separate_terminal_and_missing_price(self):
        h=['Type','Weight Category (kgs)','Terminal Users $ 2026/2027 (GST inclusive)','Non Terminal Users $ 2026/2027 (GST inclusive)']
        body=table(h,[['Maximum Takeoff Weight','3000','-','$20']])
        data=('<html><title>Timaru District Council</title>'+body+'</html>').encode()
        r=install_original(SOURCES,self.root,'TIU',source('TIU')['urls'][0],'fees.html',data,ocr=False)
        self.assertEqual((r['acquisition'],r['candidates']),('MANUAL_IMPORT',1))
        self.assertEqual(reindex(self.root,SOURCES)['row_evidence_status'],{'ROW_MATCH':1})

    def test_manual_unrelated_workbook(self):
        import openpyxl
        w=openpyxl.Workbook();w.active.append(['Name','Unit','Capacity','Cost'])
        w.active.append(['Water','m3',40,200]);b=io.BytesIO();w.save(b)
        r=install_original(SOURCES,self.root,'TRN','','tariff.xlsx',b.getvalue(),ocr=False)
        self.assertEqual(r['candidates'],0)
        self.assertEqual(r['issues'][0]['issue'],'NO_RECOGNIZED_TARIFF_TABLE')

    def test_tallinn_rejects_missing_end_section(self):
        from unittest.mock import Mock
        from international_tariffs import tallinn
        cover=Mock()
        cover.get_text.return_value='AS Tallinna Lennujaam Valid from 01.01.2026'
        page=Mock()
        page.get_text.return_value='7. Tallinn airport charges\n7.2 Passenger charge'
        page.search_for.return_value=[Mock(y1=10)]
        page.rect.height=100
        page.find_tables.return_value.tables=[]
        with self.assertRaisesRegex(ValueError,'boundary'):
            tallinn([cover,page],{},[])
        page.get_text.return_value+='\n8. Unexpected airport'
        with self.assertRaisesRegex(ValueError,'Unexpected airport'):
            tallinn([cover,page],{},[])

    def test_manual_replay_only_with_unique_matching_origin(self):
        src=source('GUL')
        link=src['urls'][0]
        def upload(url,data):
            return install_original(SOURCES,self.root,'GUL',url,'rates.html',data,ocr=False)
        def outage():
            with patch('data_collector.download',side_effect=OSError('403')),patch('data_collector.time.sleep'):
                return collect(src,self.root)
        upload('',sample_html())
        upload(link+'other',sample_html())
        self.assertFalse(outage()['records'])
        result=upload(link,sample_html())
        run=outage()
        self.assertEqual(len(run['records']),2)
        self.assertEqual(run['records'][0]['sha256'],result['sha256'])
        self.assertEqual([x['state'] for x in run['events']],['ERROR','LOCAL_REPLAY'])
        self.assertEqual(run['events'][1]['acquisition'],'MANUAL_IMPORT')
        self.assertEqual(run['events'][1]['fallback'],'ONLINE_FAILED_USE_MANUAL_ORIGINAL')
        upload(link,sample_html().replace(b'12.00',b'15.00'))
        self.assertFalse(outage()['records'])
