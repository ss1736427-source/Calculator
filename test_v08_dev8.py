"""Conservative isolated-number recovery tests (models not required)."""
import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image
import pymupdf
from scan_digits import canonical_numeric, isolated_numeric_agreement
from scan_table import extract_scan
from test_v08_dev7 import FOREIGN


def agreement(value, kind):
    return {'kind': kind, 'value': value, 'status': 'AGREED_REVIEW' if value else 'UNREADABLE',
            'glyph': {'clean':value}, 'ocr': {'original':value}}


def extract(body, reads, airport='VVO', merged=()):
    rows=[FOREIGN,*body]
    xs=[30+i*170 for i in range(7)]
    ys=[80+i*75 for i in range(len(rows)+1)]
    w,h=xs[-1]+30,ys[-1]+50
    hr,vr=np.zeros((h,w),dtype=bool),np.zeros((h,w),dtype=bool)
    words=[]
    for i,r in enumerate(rows):
        for j,t in enumerate(r):
            if t:
                words.append({'text':t,'box':[xs[j]+15,ys[i]+10,xs[j]+35,ys[i]+25],
                              'confidence':None,'backend':'PYMUPDF_TESSERACT'})
    for x in xs: vr[ys[0]:ys[-1],x-2:x+3]=True
    for y in ys: hr[y-2:y+3,xs[0]:xs[-1]]=True
    for ix in merged:
        for x in xs[2:-1]: vr[ys[ix+1]:ys[ix+2],x-2:x+3]=False
    img=Image.new('L',(w,h),255)
    raster=(words,xs,ys,hr,vr,0,w,h,img,img)
    def read(_a,_b,box,kind,_tess):
        return agreement(reads.get((ys.index(box[1]),kind),''),kind)
    with pymupdf.open() as doc:
        page=doc.new_page(width=w,height=h)
        with patch('scan_table.raster_page',return_value=raster),patch('scan_digits.isolated_numeric_agreement',side_effect=read):
            return extract_scan(page,{'airport':airport},2,'fixture')


class IsolatedNumbers(unittest.TestCase):
    def test_normalize_only_explicit_separators(self):
        self.assertEqual(canonical_numeric('2. 1. 3.','ITEM'),'2.1.3')
        self.assertEqual(canonical_numeric('1 234,50','AMOUNT'),'1234.50')
        for s in ('1 10','I.1','2,2','1\n2'):
            self.assertEqual(canonical_numeric(s,'ITEM'),'')
        for s in ('1 23.50','1\n234.50','1,234','12.50 14.00','-12.50','2.3','2.50%'):
            self.assertEqual(canonical_numeric(s,'AMOUNT'),'')

    def test_two_methods_and_any_valid_conflict(self):
        for glyph,ocr,expected in [
            (['2.3.','2.3'],['2.3',''],'2.3'),
            (['2.3','2.4'],['2.3','2.3'],''),
            (['2.3','2.3'],['2.3','2.4'],''),
            (['2.3','2.3'],['',''],''),
            (['',''],['2.3','2.3'],''),
        ]:
            with patch('scan_digits.read_numeric_cell',side_effect=glyph),patch('scan_digits.read_cell_english',side_effect=ocr):
                result=isolated_numeric_agreement(None,None,(0,0,100,100),'ITEM','fixture')
                self.assertEqual(result['value'],expected)
                self.assertEqual(result['status']=='AGREED_REVIEW',bool(expected))

    def test_failed_ocr_is_optional_not_fatal(self):
        with patch('scan_digits.read_numeric_cell',return_value='3.7'),patch('scan_digits.read_cell_english',side_effect=RuntimeError('OCR unavailable')):
            self.assertEqual(isolated_numeric_agreement(None,None,(0,0,100,100),'ITEM','fixture')['status'],'READ_FAILED')

    def test_add_and_price_recovery_keeps_confirmable_existing_row(self):
        body=[['1.1','Услуга A','USD/service','10.00','01.01.2026',''],
              ['1.2;','Услуга B','USD/service','17.00','02.01.2026',''],
              ['1.3','Услуга C','USD/service','12.50 i','03.01.2026','']]
        old,*_=extract(body,{})
        rows,issues,ev,_=extract(body,{(2,'ITEM'):'1.2',(2,'AMOUNT'):'17.00',(3,'AMOUNT'):'12.50'})
        self.assertEqual([r['item'] for r in rows],['1.1','1.2','1.3'])
        self.assertEqual(old[0],rows[0])
        self.assertEqual(rows[1]['rate_raw'],'17.00')
        self.assertEqual(rows[2]['rate_raw'],'12.50')
        self.assertTrue(all(r['status']=='REVIEW' and not r['calculable'] and not r['rate'] for r in rows))
        self.assertEqual(rows[1]['ocr_review'],'ISOLATED_NUMERIC_AGREEMENT_REVIEW')
        self.assertEqual(issues[0]['recovered_items'],1)
        self.assertEqual(issues[0]['recovered_amounts'],1)
        self.assertEqual(ev['numeric_recovery'][0]['original_item'],'1.2;')
        self.assertEqual(ev['numeric_recovery'][1]['original_rate'],'12.50 i')
        self.assertEqual(ev['rejected_rows'],[])
        self.assertTrue(rows[1]['row_bbox'] and rows[1]['rate_bbox'])

    def test_no_guess_on_duplicate_conflict_formula_or_merged_cells(self):
        body=[['1.1','Услуга A','USD/service','10.00','01.01.2026',''],
              ['1.1;','Дубль','USD/service','17.00','02.01.2026',''],
              ['1.3;','Конфликт','USD/service','12.50','03.01.2026',''],
              ['1.4;','Формула','USD/service','20.00 + 4','03.01.2026',''],
              ['1.5;','Слияние','USD/service','21.00','03.01.2026','']]
        reads={(i,'ITEM'):v for i,v in enumerate(['1.1','1.1','1.3','1.4','1.5'],1)}
        reads.update({(i,'AMOUNT'):v for i,v in enumerate(['10.00','17.00','12.55','24.00','21.00'],1)})
        rows,_,entry,_=extract(body,reads,merged=(4,))
        self.assertEqual([r['item'] for r in rows],['1.1'])
        self.assertEqual([a['outcome'] for a in entry['numeric_recovery']],['DUPLICATE_ITEM','UNRESOLVED'])
        self.assertEqual(entry['numeric_recovery'][1]['price_read']['status'],'PRIMARY_PRICE_CONFLICT')
        self.assertEqual(len(entry['rejected_rows']),4)

if __name__=='__main__':unittest.main()
