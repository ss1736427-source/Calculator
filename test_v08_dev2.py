import csv, hashlib, json, tempfile, unittest
from pathlib import Path
import pymupdf
from data_collector import merge_candidates
from catalog_index import reindex, metadata, pass_sections, section_for, enrich_row
from test_catalog import ROW, LED_TITLE

class Dev2Regression(unittest.TestCase):
    def test_partial_run_keeps_other_airports_and_missing_documents(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'candidates.csv'; fields=['airport','sha256','label','rate']
            initial=[dict(airport=a,sha256=a,label='old',rate='100') for a in ('SVO','LED','DME','VVO')]
            merge_candidates(p,initial,fields)
            merge_candidates(p,[dict(initial[0],label='replayed',rate='100')],fields)
            merge_candidates(p,[],fields)
            with p.open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f,delimiter=';'))
            self.assertEqual({r['airport'] for r in rows},{'SVO','LED','DME','VVO'})
            self.assertEqual(len(rows),4)
            self.assertEqual(rows[0]['label'],'replayed')

    def test_new_hash_archives_old_observation_and_keeps_other_airport(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); folder=root/'LED';folder.mkdir()
            entries=[]; candidates=[]
            for n in (1,2):
                body=f'%PDF-{n}'.encode(); sha=hashlib.sha256(body).hexdigest()
                (folder/(sha+'.pdf')).write_bytes(body)
                entries.append(dict(sha256=sha,format='.pdf'))
                candidates.append(dict(ROW,sha256=sha,rate=str(n)))
            (folder/'versions.json').write_text(json.dumps({ROW['url']:entries}))
            merge_candidates(root/'candidates.csv',candidates,list(ROW))
            info=reindex(root)
            self.assertEqual(info['rows'],2)
            self.assertEqual(info['archive_only'],1)
            self.assertEqual(info['airport_rows'],{'LED':1})
            with (root/'catalog.csv').open(encoding='utf-8-sig') as f:rs=list(csv.DictReader(f,delimiter=';'))
            self.assertEqual([r['observation_state'] for r in rs],['OLDER_OBSERVATION','LATEST_OBSERVED'])

    def test_explicit_dates_not_order_dates(self):
        self.assertEqual(metadata('УТВЕРЖДЕНО приказом от 20.11.2026 Прейскурант на услуги АО «Терминал» для физических лиц с 11 декабря 2026 г. Цена в руб.',{})['document_start'],'2026-12-11')
        self.assertEqual(metadata('Утверждено приказом от 20.11.2026. Прейскурант на услуги. Цена в руб.',{})['document_start'],'UNKNOWN')
        r=enrich_row(ROW,metadata(LED_TITLE,ROW),'SHA256_OK')
        self.assertEqual((r['effective_from'],r['effective_from_basis'],r['effective_to_basis']),('2026-01-01','DOCUMENT_EXPLICIT','NOT_STATED'))

    def test_cross_page_pass_sections(self):
        # Reproduce two headings on page one and a second tariff table on page two.
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'sample.pdf';doc=pymupdf.open();page=doc.new_page()
            # Built-in Unicode font with Cyrillic glyphs.
            font=pymupdf.Font('cjk')
            for y,phrase in [(55,'Прейскурант на оказание услуг по изготовлению пропусков'),(70,'(для сторонних контрагентов)'),(650,'Прейскурант на оказание услуг по изготовлению пропусков'),(665,'(для государственных учреждений)')]:
                tw=pymupdf.TextWriter(page.rect);tw.append((40,y),phrase,font=font,fontsize=11);tw.write_text(page)
            doc.new_page();doc.save(p);doc.close()
            markers=pass_sections(p)
            a=section_for(dict(page='1',table_bbox='[40,100,500,200]'),markers)
            b=section_for(dict(page='2',table_bbox='[40,50,500,200]'),markers)
            self.assertEqual(a['customer_category'],'THIRD_PARTY')
            self.assertEqual(b['customer_category'],'GOVERNMENT')
            m=metadata('Прейскурант на оказание услуг по изготовлению пропусков',ROW)
            self.assertNotEqual(enrich_row(dict(ROW,**a),m,'SHA256_OK')['variant_id'],enrich_row(dict(ROW,**b),m,'SHA256_OK')['variant_id'])

    def test_same_variant_conflicting_price_flags_both_not_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); folder=root/'LED'; folder.mkdir()
            data=b'%PDF-fixture'; sha=hashlib.sha256(data).hexdigest()
            (folder/(sha+'.pdf')).write_bytes(data)
            (folder/'versions.json').write_text(json.dumps({ROW['url']:[dict(sha256=sha,format='.pdf')]}))
            (folder/(sha+'.evidence.json')).write_text(json.dumps({'sha256':sha,'pages':[{'text':LED_TITLE}]}))
            base=dict(ROW,sha256=sha)
            merge_candidates(root/'candidates.csv',[base,dict(base,row='2',rate='700.00')],list(ROW))
            result=reindex(root)
            self.assertEqual(result['rows'],2)
            self.assertEqual(result['price_conflicts'],2)
