"""Regression cases for VVO scanned header recovery (no OCR models required)."""
import unittest
from unittest.mock import patch
import numpy as np
import pymupdf
from scan_table import extract_scan, vvo_header
from tariff_parser import document_scope

FOREIGN = ['No','Наименование/ Service designation','Елиница измерения/unit',
           'Стоимость в долларах США, без HJIC/Tariff in USD, VAT not included',
           'Действия/effective date','Примечания / Remarks']
PERSON = ['№п/п','Наименование услуг','Е ан измерения','a aii i Деиствии',
          'включая Ценав руб, НДС 22%']

def extract(header, body, above=False, airport='VVO', merged=()):
    n=len(header)
    # The first rule can be immediately below the column heading.
    xs=[30+170*i for i in range(n+1)]
    w=xs[-1]+30
    rows=[header,*body]
    ys=[80+75*i for i in range(len(rows)+1)]
    h=ys[-1]+50
    words=[]
    hr=np.zeros((h,w),dtype=bool)
    vr=np.zeros((h,w),dtype=bool)
    for i, row in enumerate(rows):
        for j,t in enumerate(row):
            if t:
                words.append(dict(text=t,box=[xs[j]+15,ys[i]+10,xs[j]+35,ys[i]+25],
                                  confidence=None,backend='PYMUPDF_TESSERACT'))
    for y in ys[1:] if above else ys:
        hr[y-2:y+3,xs[0]:xs[-1]]=True
    for x in xs:
        vr[ys[0]:ys[-1],x-2:x+3]=True
    for row_index in merged:
        for x in xs[2:-1]:
            vr[ys[row_index+1]:ys[row_index+2],x-2:x+3]=False
    raster=(words,xs,ys[1:] if above else ys,hr,vr,0,w,h)
    with pymupdf.open() as doc:
        page=doc.new_page(width=w,height=h)
        with patch('scan_table.raster_page',return_value=raster):
            return extract_scan(page,{'airport':airport},2,'fixture')

class VVORecoveryTests(unittest.TestCase):
    def test_bilingual_damaged_header(self):
        rows,issues,evidence,_=extract(FOREIGN,[['2.1.4','Обслуживание','USD/service','2 530.61','01.01.2026',''],['3','Стоянка','USD/hour','17.00','02.01.2026','']])
        self.assertEqual(len(rows),2)
        self.assertEqual(evidence['header_origin'],'GRID_HEADER_CUES')
        self.assertEqual(evidence['raw_header'],FOREIGN)
        self.assertEqual(rows[0]['effective_date'],'2026-01-01')
        self.assertEqual(rows[0]['vat'],'EXCLUDED')
        self.assertEqual(rows[0]['currency'],'USD')
        self.assertEqual(rows[0]['rate_raw'],'2 530.61')
        self.assertEqual(rows[0]['rate'],'')
        self.assertEqual(rows[0]['ocr_review'],'CONFIDENCE_UNAVAILABLE')
        self.assertTrue(all(r['status']=='REVIEW' and not r['calculable'] for r in rows))

    def test_header_above_first_rule_includes_first_data_row(self):
        rows,_,entry,_=extract(FOREIGN,[['2.1.3','Услуга','USD/service','1441.71','01.01.2026',''],
                                        ['2.1.4','Услуга 2','USD/service','2 530.61','01.01.2026','']],above=True)
        self.assertEqual(entry['header_origin'],'ABOVE_FIRST_RULE')
        self.assertIsNone(entry['recognized_header_row'])
        self.assertTrue(entry['header_bbox'])
        self.assertEqual([r['row'] for r in rows],[1,2])
        self.assertEqual([r['item'] for r in rows],['2.1.3','2.1.4'])

    def test_non_operator_ordinal_with_one_ocr_error_is_not_rate(self):
        body=[['1','2','3 i','4','5'],['1.1','Услуга зала','пассажир','11.12.2026','1000.00']]
        rows,_,entry,_=extract(PERSON,body)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['item'],'1.1')
        self.assertEqual(rows[0]['vat'],'INCLUDED')
        self.assertEqual(rows[0]['currency'],'RUB')
        self.assertEqual(rows[0]['effective_date'],'2026-12-11')
        self.assertEqual(document_scope('для физических лиц и сторонних организаций'),'NON_OPERATOR')
        self.assertEqual(entry['raw_header'],PERSON)

    def test_no_invented_vat_or_currency(self):
        h=vvo_header([*PERSON[:4],'включая НДС 22%'],['1','2','3','4','5'])
        self.assertEqual(h['currency'],'UNKNOWN')
        h=vvo_header([*PERSON[:4],'Цена в руб, 22%'],['1','2','3','4','5'])
        self.assertEqual(h['vat'],'UNKNOWN')

    def test_reject_footers_and_other_airports(self):
        body=[['1.1','Услуга','USD','10.00','01.01.2026',''],['2','Услуга','USD','11.00','01.01.2026','']]
        for hdr,airport in ((FOREIGN,'LED'),([*FOREIGN[:5],'Подпись'],'VVO')):
            rows,issues,_,_=extract(hdr,body,above=True,airport=airport)
            self.assertEqual(rows,[])
            self.assertEqual(issues[0]['issue'],'OCR_NO_SUPPORTED_TARIFF_GRID')
        self.assertIsNone(vvo_header(PERSON,['1','2','x','y','5']))

    def test_merged_and_empty_rate_cells_remain_only_evidence(self):
        body=[['1','2','3','4','5'],
              ['1','Группа','текст','', 'к'],
              ['1.1','Группа','текст','', ''],
              ['1.2','Услуга','пасс','11.12.2026','100.00']]
        rows,_,entry,_=extract(PERSON,body,merged=(1,))
        self.assertEqual([r['item'] for r in rows],['1.2'])
        self.assertEqual({r['reason'] for r in entry['rejected_rows']},
                         {'OCR_RECOVERED_MERGED_DATA_CELLS','OCR_RECOVERED_RATE_CELL_EMPTY'})

if __name__=='__main__':unittest.main()
