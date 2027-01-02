import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf
from PIL import Image

from rate_verification import check_page, verify_document, read_amount
from row_evidence import bind_rows, row_hash
from scan_table import DPI, deskew, grid, reconstruct
from tariff_normalizer import enrich

HEADER=['№','Наименование','Единица измерения','Стоимость в рублях без НДС','Дата начала действия','Примечания']


class RateVerificationTests(unittest.TestCase):
    def fixture(self):
        # Generate a raster-only PDF with explicit adjacent tariff rows.
        with pymupdf.open() as text:
            p=text.new_page(width=600,height=220)
            xs=[20,80,300,375,455,515,580];ys=[20,60,110,160,200]
            for x in xs:p.draw_line((x,ys[0]),(x,ys[-1]),width=.7)
            for y in ys:p.draw_line((xs[0],y),(xs[-1],y),width=.7)
            for y,item,amount in [(90,'1.1','514.00'),(140,'1.2','393.00')]:
                p.insert_text((34,y),item,fontsize=12,fontname='tiro')
                p.insert_text((390,y),amount,fontsize=12,fontname='tiro')
            pix=p.get_pixmap(dpi=DPI,colorspace=pymupdf.csGRAY,alpha=False)
            with pymupdf.open() as doc:
                p=doc.new_page(width=600,height=220);p.insert_image(p.rect,pixmap=pix)
                body=doc.tobytes()
        digest=hashlib.sha256(body).hexdigest()
        with pymupdf.open(stream=body,filetype='pdf') as doc:
            page=doc[0];pix=page.get_pixmap(dpi=DPI,colorspace=pymupdf.csGRAY,alpha=False)
            im,angle=deskew(Image.frombytes('L',(pix.width,pix.height),pix.samples))
            _,xs,ys,hr,_=grid(im)
            _,cells=reconstruct([],xs,ys,hr,angle,pix.width,pix.height,page.rect)
        entry=dict(page=1,method='OCR_REVIEW',dpi=DPI,rotation_degrees=angle,grid_columns=xs,
                   grid_rows=ys,raw_header=HEADER,rows=cells,recognized_header_row=1)
        rows=[]
        for i,item,amount in [(1,'1.1','514.00'),(2,'1.2','393.00')]:
            row=dict(airport='TST',sha256=digest,page='1',row=str(i+1),item=item,label='service',
                     unit='руб/т',rate='',rate_raw=amount,rate_kind='OCR_UNCERTAIN',currency='RUB',
                     vat='EXCLUDED',extraction_method='OCR_GRID',row_bbox=cells[i]['bbox'],
                     rate_bbox=cells[i]['cells'][3]['bbox'],status='REVIEW',calculable=False)
            rows.append(enrich(row))
        return body,digest,entry,rows

    def test_reads_exact_original_and_detects_wrong_candidate(self):
        from ocr_support import locate_tessdata, embedded_ready
        data=locate_tessdata()
        if not data or not embedded_ready(data):self.skipTest('bundled OCR unavailable')
        body,_,entry,rows=self.fixture()
        wrong=dict(rows[1],rate_raw='939.00')
        swapped=dict(rows[0],rate_bbox=rows[1]['rate_bbox'])
        with pymupdf.open(stream=body,filetype='pdf') as doc:
            values=check_page(doc[0],entry,[rows[0],wrong,swapped],data)
        self.assertEqual(values[row_hash(rows[0])]['rate_check'],'MATCH')
        self.assertEqual(values[row_hash(wrong)]['rate_check'],'CONFLICT')
        self.assertEqual(values[row_hash(wrong)]['rate_observed'],'393.00')
        self.assertEqual(values[row_hash(swapped)]['rate_check'],'UNREADABLE')

    def test_original_hash_and_manifest_are_required(self):
        body,digest,entry,rows=self.fixture()
        evidence=dict(sha256=digest,pages=[entry])
        evidence['row_manifest']=bind_rows(rows,evidence['pages'])
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);path=folder/(digest+'.pdf')
            path.write_bytes(body+b'changed')
            with patch('rate_verification.check_page') as reader:
                self.assertEqual(verify_document(folder,digest,evidence,rows,{row_hash(r) for r in rows},('dummy','fingerprint')), {})
                reader.assert_not_called()
            path.write_bytes(body)
            with patch('rate_verification.check_page') as reader:
                self.assertEqual(verify_document(folder,digest,evidence,rows,set(),('dummy','fingerprint')), {})
                reader.assert_not_called()

    def test_disagreeing_optical_read_and_sign_do_not_pass(self):
        # Same template result but independent OCR reports a different value.
        from scan_labels import numeric_crop
        im=Image.new('L',(100,36),255)
        with patch('scan_labels.numeric_crop',return_value=im), \
             patch('scan_digits.read_at_threshold',return_value='514.00'), \
             patch('scan_labels.decimal_dot',return_value=True), \
             patch('scan_labels.optical_read',side_effect=['514.00']*3+['541.00']*3):
            self.assertEqual(read_amount(im,im,'fixture'),'')
        with patch('scan_labels.numeric_crop',return_value=im), \
             patch('scan_digits.read_at_threshold',return_value='514.00'), \
             patch('scan_labels.decimal_dot',return_value=True), \
             patch('scan_labels.optical_read',side_effect=['514.00']*5+['-514.00']):
            self.assertEqual(read_amount(im,im,'fixture'),'')
