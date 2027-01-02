"""Optical checks must be independent of approval and of the source file name."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
import pymupdf

import scan_labels as labels
from scan_table import trailing_row
from local_ui import label_image
from row_evidence import bind_rows


class CellReadTests(unittest.TestCase):
    def test_bilingual_header_needs_two_matching_reads(self):
        from scan_table import bilingual_header
        row=['№','Наименование/ Service designation','измерения',
             'Стоимость в долларах США, без НДС/Тариф in USD, VAT not included',
             'Дата начина о -','Примечания / Remarks']
        good={2:'Единица измерения',4:'Дата начала действия'}
        bad={2:'Единица измерения',4:'Текст не читается'}
        with patch.object(labels,'view_for',return_value=object()), \
                patch.object(labels,'column_read',side_effect=[good,bad,good,good,bad,bad]):
            result=bilingual_header(row,{},list(range(7)),None,'')
            self.assertEqual(result[0]['currency'],'USD')
            self.assertEqual(result[1][4],good[4])
            self.assertIsNone(bilingual_header(row,{},list(range(7)),None,''))
            row[3]+=' VAT included'
            self.assertIsNone(bilingual_header(row,{},list(range(7)),None,''))

    def test_scales_confirm_whole_cell(self):
        bad='за I пассажира (от 2 лет и старте)'
        recovered='за 1 пассажира (от 2 лет и старше)'
        self.assertEqual(labels.resolve(bad,recovered,recovered),(recovered,'AGREED'))
        self.assertEqual(labels.resolve(bad,'за 1 пассажира','за 1 пассажира'),(bad,'CHECK'))
        self.assertTrue(labels.suspicious('в пачке ?'))
        self.assertTrue(labels.suspicious('заnyОБО emai среде'))
        self.assertEqual(labels.resolve('автобус 15','автобус 10','автобус 12'),
                         ('автобус 15','CHECK'))

    def test_read_again_even_when_first_pass_looks_plausible(self):
        with patch.object(labels,'column_read',side_effect=[
                {2:'до 5 листов',3:'до 30 листов'}, {2:'до 5 листов'}, {}]) as reader:
            result=labels.read_column({2:object(),3:object()},{2:'до 8 листов',3:'до 30 листов'},'','rus')
        self.assertEqual(set(reader.call_args_list[0].args[0]),{2,3})
        self.assertEqual(set(reader.call_args_list[1].args[0]),{2})
        self.assertEqual(result[3],('до 30 листов','AGREED'))

    def test_changed_quantity_stays_under_review(self):
        with patch.object(labels,'column_read',side_effect=[
                {2:'до 5 листов'}, {2:'до 5 листов'}, {},{0:'до 5 листов'},{0:'до 5 листов'}]):
            result=labels.read_column({2:object()},{2:'до 8 листов'},'','rus',labels.Counter())
        self.assertEqual(result[2],('до 5 листов','CHECK'))

    def test_document_lexicon_never_supplies_a_word(self):
        vocab=labels.Counter({'тариф':7})
        with patch.object(labels,'column_read',return_value={0:'Гариф за стоянку'}):
            value,_=labels.isolated_retry(None,'Гариф за стоянку',('Гариф за стоянку','AGREED'),'','rus',vocab)
        self.assertEqual(value,'Гариф за стоянку')
        with patch.object(labels,'column_read',return_value={0:'Тариф за стоянку'}):
            value,_=labels.isolated_retry(None,'Гариф за стоянку',('Гариф за стоянку','AGREED'),'','rus',vocab)
        self.assertEqual(value,'Тариф за стоянку')

    def test_different_languages_and_markers(self):
        self.assertEqual(labels.language_for('Доставка / Delivery',True),'rus+eng')
        self.assertEqual(labels.language_for('An-140, An-24, An-26',False),'eng')
        rows=[dict(page=1,row=i,extraction_method='OCR_GRID') for i in [3,4]]
        ref={'page':1,'adaptive_read':{'labels':[dict(row=3,marker='2'),dict(row=4,marker='')]}}
        note={'page':4,'method':'OCR_REVIEW','text':'2 - Действует в сезон. 3 - Прочие условия.'}
        labels.bind_references(rows,[ref,note])
        self.assertEqual(rows[0]['row_note'],'Сноска 2 · стр. 4. Действует в сезон.')
        self.assertNotIn('row_note',rows[1])
        rows[0]['row_note']=''
        labels.bind_references(rows,[ref,note,{**note,'page':5}])
        self.assertEqual(rows[0]['row_note'],'Сноска 2')

    def test_physical_bilingual_lines(self):
        cut=Image.new('L',(220,100),255)
        draw=ImageDraw.Draw(cut)
        for y in [10,55]:
            draw.rectangle((4,y,130,y+25),fill=0)
        en={1:'USD per PAX per hour'}
        ru={1:'долларов США/пасс/час /'}
        with patch.object(labels,'column_read',side_effect=[en,en,ru,ru,{},{}]):
            self.assertEqual(labels.usd_units({1:cut},'')[1],ru[1]+' '+en[1])
        with patch.object(labels,'column_read',side_effect=[en,{1:'USD per PAX'},ru,ru,{},{}]):
            self.assertFalse(labels.usd_units({1:cut},''))

    def test_real_vertical_ends_and_complete_numeric_columns_required(self):
        img=Image.new('L',(601,260),255)
        xs=list(range(35,590,100))
        draw=ImageDraw.Draw(img)
        for x in xs:
            draw.line((x,119,x,194),fill=0,width=2)
        words=[dict(box=(x+10,140,x+72,165),text=text) for x,text in
               zip(xs,['8.3.','Реклама','см','01.03.2026','60.00'])]
        self.assertEqual(trailing_row(words,xs,[20,80,120],img),195)
        self.assertIsNone(trailing_row(words[:-1],xs,[20,80,120],img))
        draw.line((135,149,135,194),fill=255,width=4)
        self.assertIsNone(trailing_row(words,xs,[20,80,120],img))

    def test_no_price_repair_for_formula_or_conflicting_amount(self):
        rows=[['1','label','hour',v,'01.01.2027',''] for v in ['5.50 у','50.00 %','-50.00 у','50.00 у']]
        with patch.object(labels,'view_for',return_value=Image.new('L',(65,80))), \
             patch.object(labels,'local_edges',return_value=(0,65)), \
             patch.object(labels,'read_digits',return_value='50.00'), \
             patch.object(labels,'column_read',return_value={i:'50.00' for i in range(4)}):
            changes=[]
            labels.numeric_debris(rows,[{}]*4,list(range(7)),0,None,'',{'v':3},
                                  lambda *args:changes.append(args))
        self.assertEqual(changes,[(3,3,'50.00','ISOLATED_AMOUNT')])

    def test_wrapped_units_agreement_across_languages(self):
        cut=Image.new('L',(220,100),255)
        draw=ImageDraw.Draw(cut)
        for y in (10,55):
            draw.rectangle((4,y,130,y+25),fill=0)
        ru={(1,0):'долларов США/час/ 9$Р'}
        en={(1,0):'omnapos CIUA/aac/ USD',(1,1):'per hour'}
        with patch.object(labels,'column_read',side_effect=[ru,en,ru,en,ru,en]):
            self.assertEqual(labels.wrapped_units({1:cut},'')[1],'долларов США/час/ USD per hour')
        with patch.object(labels,'column_read',side_effect=[ru,en,ru,en,ru,{**en,(1,1):'per minute'}]):
            self.assertFalse(labels.wrapped_units({1:cut},''))

    def test_decimal_point_must_be_visible_and_two_reads_must_agree(self):
        cut=Image.new('L',(95,50),255)
        pen=ImageDraw.Draw(cut)
        for x in (4,19,45,60):
            pen.rectangle((x,8,x+9,37),fill=0)
        pen.rectangle((34,34,37,37),fill=0)
        self.assertTrue(labels.decimal_dot(cut))
        changes=[]
        def attempt(v):
            with patch.object(labels,'view_for',return_value=cut), \
                 patch.object(labels,'local_edges',return_value=(0,95)), \
                 patch.object(labels,'read_digits',return_value='55.71'), \
                 patch.object(labels,'column_read',side_effect=[{0:'55.71'},{0:v},{}]):
                labels.numeric_debris([['1','label','hour','55-21','01.01.2027','']],
                                      [{}],list(range(7)),0,None,'',{'v':3},
                                      lambda *args:changes.append(args))
        attempt('55.21')
        self.assertFalse(changes)
        attempt('55.71')
        self.assertEqual(changes,[(0,3,'55.71','BASELINE_DECIMAL')])
        changes.clear()
        pen.rectangle((34,34,37,37),fill=255)
        pen.rectangle((33,20,40,22),fill=0)
        self.assertFalse(labels.decimal_dot(cut))
        attempt('55.71')
        self.assertFalse(changes)

    def test_preview_uses_bound_boxes(self):
        with tempfile.TemporaryDirectory() as tmp, pymupdf.open() as pdf:
            pdf.new_page(width=200,height=100)
            data=pdf.tobytes()
            import hashlib
            digest=hashlib.sha256(data).hexdigest()
            path=Path(tmp)/(digest+'.evidence.json')
            pages=[dict(page=1,method='OCR_REVIEW',rows=[dict(cells=[{},dict(bbox=[10,20,110,40]),dict(bbox=[110,20,150,40])])])]
            ev=dict(sha256=digest,pages=pages,row_manifest=bind_rows([],pages))
            path.write_text(json.dumps(ev),encoding='utf-8')
            self.assertTrue(label_image(Path(tmp),digest,data,1,1).startswith(b'\x89PNG'))
            with self.assertRaises(ValueError):
                label_image(Path(tmp),digest,data,1,0)
            self.assertNotEqual(label_image(Path(tmp),digest,data,1,1,'unit'),
                                label_image(Path(tmp),digest,data,1,1))
            with self.assertRaises(ValueError):
                label_image(Path(tmp),digest,data,1,1,'other')
            pages[0]['rows'][0]['cells'][1]['bbox'][2]=150
            path.write_text(json.dumps(ev),encoding='utf-8')
            with self.assertRaises(ValueError):
                label_image(Path(tmp),digest,data,1,1)

    def test_compact_crop_preserves_printed_marks(self):
        im=Image.new('L',(400,250),255)
        pen=ImageDraw.Draw(im)
        pen.rectangle((150,90,160,119),fill=0)
        pen.rectangle((165,115,169,119),fill=0)
        pen.rectangle((174,90,184,119),fill=0)
        pen.rectangle((190,80,194,88),fill=0)
        cropped=labels.compact_crop(im)
        self.assertEqual(cropped.size,(51,46))
        self.assertEqual(sum(p<175 for p in cropped.getdata()),sum(p<175 for p in im.getdata()))
        self.assertIsNone(labels.compact_crop(Image.new('L',(80,80),255)))

    def test_compact_amount_rejects_conflict_formula_and_blank(self):
        cut=Image.new('L',(110,50),255)
        pen=ImageDraw.Draw(cut)
        for x in (4,19,45,60):
            pen.rectangle((x,8,x+9,37),fill=0)
        pen.rectangle((34,34,37,37),fill=0)
        with patch.object(labels,'read_digits',return_value='55.71'):
            for readings,want in [(['55.71','55.71','55.71'],'55.71'),
                                  (['55.71','55.71','55.21'],''),
                                  (['55.71','55.71','-55.71'],''),
                                  (['55.71','50%','55.71'],''),
                                  (['55.71','55.71',''],'55.71')]:
                with patch.object(labels,'optical_read',side_effect=readings):
                    self.assertEqual(labels.compact_amount(cut,''),want)
        self.assertEqual(labels.compact_amount(Image.new('L',(100,50),255),''),'')

    def test_distant_dust_not_a_printed_note(self):
        cut=Image.new('L',(500,400),255)
        pen=ImageDraw.Draw(cut)
        for x in (100,120,160,180):
            pen.rectangle((x,100,x+10,129),fill=0)
        pen.rectangle((145,125,149,129),fill=0)
        pen.rectangle((420,320,421,321),fill=0)
        self.assertLess(labels.numeric_crop(cut).height,50)
        # A nearby superscript or a full-size remote note must be retained.
        pen.rectangle((200,82,206,93),fill=0)
        self.assertGreater(labels.numeric_crop(cut).height,200)

    def test_stitch_requires_every_printed_line(self):
        cut=Image.new('L',(200,120),255)
        pen=ImageDraw.Draw(cut)
        pen.rectangle((20,15,170,39),fill=0)
        pen.rectangle((20,65,170,89),fill=0)
        old='Aас = = parole'
        with patch.object(labels,'optical_read',side_effect=['Первая строка','Совершенно иной текст','12345']), \
             patch.object(labels,'compact_line_read',side_effect=[('Первая строка',True),('',False)]):
            self.assertEqual(labels.compact_label_retry(cut,old,'CHECK','','rus+eng',True),(old,'CHECK'))

    def test_numeric_unit_with_printed_quantity(self):
        cut=Image.new('L',(200,60),255)
        s='долларов США/сутки/USD per 24 hours'
        with patch.object(labels,'optical_read',side_effect=[s,s]):
            self.assertEqual(labels.compact_unit_retry(cut,''),s)
        with patch.object(labels,'optical_read',side_effect=[s,s.replace('24','12')]):
            self.assertEqual(labels.compact_unit_retry(cut,''),'')
