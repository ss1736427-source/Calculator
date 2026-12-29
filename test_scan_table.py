import unittest
from unittest.mock import patch
import numpy as np
import pymupdf
from PIL import Image, ImageDraw
from scan_table import deskew, grid, reconstruct, attach_merged_notes, extract_scan, pdf_box, scanned_header
from tariff_parser import header, document_scope


class ScanTableTests(unittest.TestCase):
    def fixture(self):
        # Ruled six-column scan. The note spans two tariff rows.
        xs=[20,100,430,570,680,820,980]
        ys=[30,100,160,225]
        img=Image.new("L",(1000,260),255)
        d=ImageDraw.Draw(img)
        for x in xs:d.line((x,ys[0],x,ys[-1]),0,width=3)
        for y in ys:d.line((xs[0],y,xs[-2] if y==160 else xs[-1],y),0,width=3)
        rows=[["№","Наименование","Единица измерения","Стоимость в рублях без НДС","Дата начала действия","Примечания"],
              ["1.1","Взлет-посадка","руб/т","1 280.50","01.01.2026","Условие"],
              ["1.2","Стоянка","час","12.50","02.01.2026","для обоих рядов"]]
        words=[]
        for i,row in enumerate(rows):
            for j,value in enumerate(row):
                x,y=xs[j]+9,ys[i]+10
                words.append({"text":value,"box":[x,y,x+12,y+15],"confidence":90.})
        cleaned,gx,gy,hr,vr=grid(img)
        return words,xs,ys,hr,vr,gx,gy

    def test_grid(self):
        _,xs,ys,_,_,gx,gy=self.fixture()
        self.assertEqual(len(gx),len(xs))
        self.assertEqual(len(gy),len(ys))
        self.assertTrue(all(abs(a-b)<=3 for a,b in zip(gx,xs)))
        self.assertTrue(all(abs(a-b)<=3 for a,b in zip(gy,ys)))

    def test_cells_and_merged_notes(self):
        words,xs,ys,hr,vr,*_=self.fixture()
        rect=pymupdf.Rect(0,0,1000,260)
        rows,cells=reconstruct(words,xs,ys,hr,0,1000,260,rect)
        self.assertEqual(rows[1][3],"1 280.50")
        attach_merged_notes(rows,cells,5,words,xs,hr,0,1000,260,rect)
        self.assertEqual(rows[1][5],"Условие для обоих рядов")
        self.assertEqual(rows[2][5],rows[1][5])
        self.assertEqual(cells[1]["merged_note_bbox"],[820.,100.,980.,225.])

    def test_block_uncertain_rate_and_provenance(self):
        words,xs,ys,hr,vr,*_=self.fixture()
        next(w for w in words if w["text"]=="12.50")["confidence"]=31.
        with pymupdf.open() as doc:
            p=doc.new_page(width=1000,height=260)
            with patch("scan_table.raster_page",return_value=(words,xs,ys,hr,vr,0,1000,260)):
                rows,issues,evidence,_=extract_scan(p,{"airport":"TEST","sha256":"abc"},1,"fixture")
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]["rate"],"1280.50")
        self.assertEqual(rows[0]["rate_bbox"],[570.,100.,680.,160.])
        self.assertEqual(rows[0]["row_note"],"Условие для обоих рядов")
        self.assertEqual(rows[1]["rate_kind"],"OCR_UNCERTAIN")
        self.assertEqual(rows[1]["rate"],"")
        self.assertEqual(rows[1]["rate_raw"],"12.50")
        self.assertTrue(all(r["status"]=="REVIEW" and not r["calculable"] for r in rows))
        self.assertEqual(evidence["method"],"OCR_REVIEW")

    def test_invalid_item_is_not_repaired(self):
        words,xs,ys,hr,vr,*_=self.fixture()
        next(w for w in words if w["text"]=="1.2")["text"]="I.2?"
        with pymupdf.open() as doc:
            p=doc.new_page(width=1000,height=260)
            with patch("scan_table.raster_page",return_value=(words,xs,ys,hr,vr,0,1000,260)):
                rows,_,evidence,_=extract_scan(p,{},1,"fixture")
        self.assertEqual(len(rows),1)
        self.assertEqual(len(evidence["rejected_rows"]),1)

    def test_scanned_header_with_damaged_unit_word(self):
        row=['№п/л', 'Наименование', 'мыша . измерения', 'Стоимость в рублях без НДС',
             'Дата начала действия', 'Примечания']
        self.assertIsNone(header(row))
        self.assertEqual(scanned_header(row)['u'],2)
        self.assertEqual(row[2],'мыша . измерения')
        self.assertIsNone(scanned_header([*row[:5],'Произвольный столбец']))

    def test_non_operator_scope_and_vat(self):
        self.assertEqual(document_scope("для физических лиц и сторонних организаций"),"NON_OPERATOR")
        self.assertEqual(document_scope("для российских эксплуатантов"),"RUSSIAN_OPERATOR")
        h=header(["№","Наименование услуг","Единица измерения","Дата начала действия","Цена в руб, включая НДС 22%"])
        self.assertEqual((h["currency"],h["vat"],h["v"]),("RUB","INCLUDED",4))

    def test_reject_narrow_grid(self):
        self.assertEqual(reconstruct([], [0,20,40,60], [0,50,100],np.zeros((100,100)),0,100,100,pymupdf.Rect(0,0,100,100)),([],[]))
