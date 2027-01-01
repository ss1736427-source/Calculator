"""Automatic format recovery, with explicit controls against guessing."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from http.client import IncompleteRead
import pymupdf
from PIL import Image, ImageDraw

from adaptive_scan import attach_periods, local_edges, printed_date
from catalog_index import coverage_changes
from data_collector import collect, download
from document_router import extract
from scan_table import scanned_header
from tariff_parser import decimal
from test_international import source, sample_html


def paired():
    return sample_html().replace(b'</table>', (
        b'<tr><td>Landing minimum charge</td><td>$10.00</td><td>$11.00</td></tr>'
        b'<tr><td>Aircraft parking flat fee per day</td><td>$20.00</td><td>$22.00</td></tr></table>'))


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.src=source('GUL')
        self.url=self.src['urls'][0]

    def read(self,html):
        with patch('data_collector.download',return_value=(html,self.url,'text/html')),patch('data_collector.time.sleep'):
            return collect(self.src,self.root)['records']

    def method(self,rows):
        p=self.root/'GUL'/(rows[0]['sha256']+'.evidence.json')
        return json.loads(p.read_text(encoding='utf-8'))['pages'][0]['reading']['method']

    def test_header_variants(self):
        base=sample_html()
        heading=b'<tr><th>Charge</th><th>Ex GST</th><th>Incl GST</th></tr>'
        for html in (base.replace(b'Ex GST',b'GST excl.'),
                     base.replace(heading,b'<tr><th rowspan="2">Charge</th><th colspan="2">GST</th></tr>'
                                           b'<tr><th>Excl.</th><th>Incl.</th></tr>'),
                     base.replace(heading,b'<tr><th>Service</th><th>Incl GST</th><th>Ex GST</th></tr>')
                         .replace(b'$12.00</td><td>$13.20',b'$13.20</td><td>$12.00')):
            rows=self.read(html)
            self.assertEqual([(r['rate'],r['vat']) for r in rows],[('12.00','GST_EXCLUDED'),('13.20','GST_INCLUDED')])

    def test_unknown_heading_learns_from_network_then_reads_new_prices(self):
        new=paired().replace(b'Ex GST',b'Base payable')
        self.assertEqual(self.read(new),[])
        self.assertEqual(self.method(self.read(paired())),'HEADER')
        learned=self.read(new)
        self.assertEqual(len(learned),6)
        self.assertEqual(self.method(learned),'LEARNED')
        changed=self.read(new.replace(b'$12.00',b'$15.00').replace(b'$13.20',b'$16.50'))
        self.assertEqual(self.method(changed),'REUSED')
        self.assertEqual([r['rate'] for r in changed[:2]],['15.00','16.50'])

    def test_do_not_train_from_corrupted_original(self):
        rows=self.read(paired())
        (self.root/'GUL'/(rows[0]['sha256']+'.html')).write_bytes(b'changed')
        self.assertEqual(self.read(paired().replace(b'Ex GST',b'Base payable')),[])

    def test_conflicting_gst_never_reconstructed(self):
        self.assertEqual(self.read(sample_html().replace(b'$13.20',b'$15.40')),[])
        self.assertEqual(self.read(sample_html().replace(b'$13.20',b'')),[])
        self.read(paired())
        self.assertEqual(self.read(paired().replace(b'Ex GST',b'Discount')),[])

    def test_changed_coverage_ignores_prices_tracks_replacements_and_loss(self):
        archive={'versions':[dict(airport='GUL',acquisition='ONLINE',url=self.url,sha256=k,
            integrity='SHA256_OK',version=i,latest_for_url=(i==2)) for i,k in enumerate(['a','b'],1)]}
        a=dict(airport='GUL',sha256='a',label='Landing',rate='10',row_evidence_status='ROW_MATCH')
        b=dict(a,sha256='b',rate='12')
        self.assertEqual(coverage_changes(archive,[a,b]),[])
        self.assertEqual(coverage_changes(archive,[a])[0]['now'],0)
        self.assertEqual(coverage_changes(archive,[a,dict(b,label='Parking')])[0]['examples'],['Landing'])

    def test_documents_in_different_languages(self):
        p=self.root/'prices.csv'
        for header,row in [
                ('Prestation;Unité;Tarif;Devise','Atterrissage;tonne;1\u202f234,50;EUR'),
                ('Währung;Leistung;Preis;Einheit','EUR;Landegebühr;1.234,50;Tonne'),
                ('Servizio;Unità;Tariffa;Valuta','Atterraggio;t;1234.50;EUR'),
                ('Ставка;Наименование услуги;Единица измерения;Валюта','1 234,50;Взлёт-посадка;тонна;EUR')]:
            p.write_text('Tarifs 2026\n'+header+'\n'+header+'\n'+row,encoding='utf-8-sig')
            rows,issues,_=extract(p,{})
            self.assertEqual([(r['rate'],r['currency']) for r in rows],[('1234.50','EUR')],(header,issues))
        self.assertIsNone(decimal('12 34,50'))

    def test_generic_pdf_table(self):
        p=self.root/'rates.pdf'
        with pymupdf.open() as doc:
            page=doc.new_page()
            page.insert_text((30,30),'Effective from 01.08.2026')
            for x in range(30,511,120):
                page.draw_line((x,70),(x,130))
            for y in range(70,131,30):
                page.draw_line((30,y),(510,y))
            for j,row in enumerate([['Service','Unit','Price','Currency'],['Aircraft landing','tonne','34.50','EUR']]):
                for i,cell in enumerate(row):
                    page.insert_text((34+120*i,90+30*j),cell)
            doc.save(p)
        rows,issues,_=extract(p,{'airport':'ZZZ'})
        self.assertEqual([(r['rate'],r['document_effective_hint']) for r in rows],[('34.50','2026-08-01')],issues)

    def test_scan_layout_drift(self):
        hdr=['No п/п','Наименование','Единица измерения','Стоимость в рублях, без НДС','Дата начала действия','Примечания']
        self.assertTrue(scanned_header(hdr))
        self.assertEqual(printed_date('02. 09. 2026'),'02.09.2026')
        self.assertFalse(printed_date('31.02.2026'))
        image=Image.new('L',(200,90),255)
        draw=ImageDraw.Draw(image)
        bounds=dict(y0=0,y1=90)
        for x in [9,95]:
            draw.line((x,0,x,89),fill=0)
        self.assertIsNone(local_edges(image,[15,105,182],bounds))
        draw.line((190,0,190,89),fill=0)
        self.assertEqual(local_edges(image,[15,105,182],bounds),[9,95,190])

    def test_footnote_must_be_unique_and_marked(self):
        note=dict(page=6,text='4. Тариф применяется в период с 29 августа 2026 года по 7 сентября 2026 года включительно.')
        for copies in (0,1,2):
            marker=dict(number='4',row=2,label='Landing')
            rows=[dict(extraction_method='OCR_GRID',page=4,row=i,label='Landing 4') for i in [2,3]]
            attach_periods(rows,[dict(page=4,adaptive_read=dict(markers=[marker]))]+[note]*copies)
            self.assertNotIn('conditions',rows[1])
            self.assertEqual(marker.get('start'),'2026-08-29' if copies==1 else None)

    def test_download_interruption(self):
        good=(b'abc',self.url,'text/html')
        for err in (TimeoutError(),IncompleteRead(b'a',2)):
            with patch('data_collector._download_verified',side_effect=[err,good]),patch('data_collector.time.sleep'):
                self.assertEqual(download(self.url,self.src['hosts']),good)
        with patch('data_collector._download_verified',side_effect=HTTPError(self.url,403,'denied',{},None)) as read:
            with self.assertRaises(HTTPError):download(self.url,self.src['hosts'])
            self.assertEqual(read.call_count,1)

    def test_numeric_crosscheck_detects_lost_separator_and_wrong_digits(self):
        from adaptive_scan import crosscheck_cells
        # Simulate the primary page OCR, glyph reader and independent cut-outs.
        image=Image.new('L',(400,70),255)
        edges=[10,70,130,190,250,310,370]
        draw=ImageDraw.Draw(image)
        for x in edges:
            draw.line((x,0,x,69),fill=0)
        cells=[dict(y0=0,y1=69,cells=[dict(bbox=[0,0,20,20]) for _ in edges[:-1]])]
        for original,second,expected in [('6973','69.73','69.73'),('69.78','69.73','69.73'),
                                         ('69.78','69.74','69.78'),('5% от 69.73','69.73','5% от 69.73')]:
            rows=[['1.1','Взлёт-посадка','т',original,'01.01.2026','']]
            audit={}
            with patch('adaptive_scan.read_at_threshold',return_value='69.73'), \
                 patch('scan_table.read_words_embedded',return_value=[]), \
                 patch('scan_table.text_of',return_value=second), \
                 patch('adaptive_scan.isolated',return_value='69.73'):
                crosscheck_cells(rows,cells,edges,0,image,'',audit)
            self.assertEqual(rows[0][3],expected)
            if expected!=original:
                self.assertEqual(audit['corrections'][0]['original'],original)

    def test_trimmed_item_number_requires_evidence(self):
        from adaptive_scan import crosscheck_cells
        image=Image.new('L',(400,70),255)
        edges=[10,70,130,190,250,310,370]
        draw=ImageDraw.Draw(image)
        for x in edges:
            draw.line((x,0,x,69),fill=0)
        cells=[dict(y0=0,y1=69,cells=[dict(bbox=[0,0,20,20]) for _ in edges[:-1]])]*2
        for second,expected in [('5.18.2','5.18.2'),('5.18.3','18.2')]:
            rows=[['5.18','Услуги','','','',''],['18.2','Стоянка','час','56.73','01.01.2026','']]
            with patch('adaptive_scan.read_at_threshold',return_value='5.18.2.'), \
                 patch('adaptive_scan.isolated',return_value=second):
                crosscheck_cells(rows,cells,edges,0,image,'',{})
            self.assertEqual(rows[1][0],expected)

    def test_loss_in_new_edition_visible_even_when_extraction_empty(self):
        from data_collector import CANDIDATE_FIELDS, merge_candidates
        from catalog_index import reindex
        from tariff_normalizer import enrich
        path=self.root/'candidates.csv'
        merge_candidates(path,[enrich(r) for r in self.read(paired())],CANDIDATE_FIELDS)
        reindex(self.root,[self.src])
        self.assertEqual(self.read(paired().replace(b'Ex GST',b'Discount')),[])
        merge_candidates(path,[],CANDIDATE_FIELDS)
        report=reindex(self.root,[self.src])
        change=report['coverage_changes'][0]
        self.assertEqual((change['before'],change['now'],change['missing']),(6,0,6))
        self.assertEqual(report['archive_only'],6)
