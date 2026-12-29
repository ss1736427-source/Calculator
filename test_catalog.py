import csv, hashlib, json, tempfile, unittest
from pathlib import Path
from catalog_index import metadata, enrich_row, reindex, UNKNOWN

LED_TITLE='ООО "Воздушные Ворота Северной Столицы" номер/number 1044-2026 Ставки аэропортовых сборов и тарифы за наземное обслуживание воздушных судов российских потребителей в аэропорту Пулково Ставки аэропортовых сборов и тарифы применяются на внутренних линиях по направлению Санкт-Петербург -Москва и в обратном направлении'
ROW=dict(airport='LED',sha256='a'*64,page='1',table_bbox='[1,2]',row='1',item='1.1.1',label='Сбор за взлет-посадку (включая стоянку)',context='Аэропортовые сборы',unit='1 тонна мвм',service_code_hint='UNKNOWN',unit_code_hint='MTOW_TONNE',rate='686.50',currency='RUB',vat='EXCLUDED',rate_kind='NUMERIC',role='UNRESOLVED',effective_date='UNKNOWN',document_effective_hint='2026-01-01',status='REVIEW',calculable='False',url='https://example.test/1044.pdf')

class CatalogTests(unittest.TestCase):
    def test_explicit_route_and_scope(self):
        m=metadata(LED_TITLE,ROW)
        self.assertEqual((m['issuer_hint'],m['document_family_hint'],m['document_consumer'],m['document_route']),('LED_NCG','AIRPORT_AND_HANDLING','RUSSIAN_OPERATOR','DOMESTIC_MOSCOW'))
        r=enrich_row(ROW,m,'SHA256_OK')
        self.assertEqual((r['series_basis'],r['service_code'],r['unit_code']),('EXPLICIT_CONTEXT','LANDING','MTOW_TONNE'))
        self.assertEqual((r['status'],r['calculable']),('REVIEW','False'))

    def test_route_series_distinct(self):
        a=enrich_row(ROW,metadata(LED_TITLE,ROW),'SHA256_OK')
        title=LED_TITLE.replace('по направлению','за исключением направления')
        b=enrich_row(ROW,metadata(title,ROW),'SHA256_OK')
        self.assertEqual(b['route_scope'],'DOMESTIC_EXCEPT_MOSCOW')
        self.assertNotEqual(a['revision_series'],b['revision_series'])

    def test_exact_comparison_different_notes(self):
        a=enrich_row(ROW,metadata(LED_TITLE,ROW),'SHA256_OK')
        b=enrich_row(dict(ROW,sha256='b'*64,rate='751.10',url='https://example.test/1067.pdf'),metadata(LED_TITLE.replace('1044','1067'),ROW),'SHA256_OK')
        self.assertEqual(a['variant_id'],b['variant_id'])
        c=enrich_row(dict(ROW,row_note='исключено обслуживание'),metadata(LED_TITLE,ROW),'SHA256_OK')
        self.assertNotEqual(a['variant_id'],c['variant_id'])

    def test_doc_number_not_cancelled(self):
        m=metadata('Считать утратившим силу Прейскурант № 01/25 от 29.01.2025. Прейскурант № 04 /25 аэропортовых сборов для российских пользователей. АО "МАШ"',ROW)
        self.assertEqual(m['document_number_hint'],'04/25')

    def test_date_intersection_and_no_fake_end(self):
        m=metadata(LED_TITLE+' период действия/term of validity _______________',ROW)
        self.assertEqual(m['document_end'],UNKNOWN)
        r=enrich_row(dict(ROW,effective_date='2026-02-01'),m,'SHA256_OK')
        self.assertEqual(r['effective_from'],'2026-02-01')
        m=metadata(LED_TITLE+' период действия/term of validity по 31.12.2026',ROW)
        self.assertEqual(m['document_end'],'2026-12-31')

    def test_non_charge_is_unknown(self):
        r=enrich_row(dict(ROW,label='Предоставление персонала',service_code_hint='SECURITY',unit='человек-час',unit_code_hint='HOUR'),metadata(LED_TITLE,ROW),'SHA256_OK')
        self.assertEqual(r['service_code'],UNKNOWN)

    def test_vvo_issuer_separation(self):
        a=metadata('Прейскурант аэропортовых сборов и тарифов за наземное обслуживание, действующих в АО «Терминал Владивосток» с 16 декабря 2026 г. для российских эксплуатантов',dict(ROW,document_effective_hint=UNKNOWN))
        b=metadata('Прейскурант аэропортовых сборов и тарифов за наземное обслуживание, действующих в АО «Международный аэропорт Владивосток» с 11 августа 2026 г. для российских эксплуатантов',dict(ROW,document_effective_hint=UNKNOWN))
        self.assertEqual(a['document_start'],'2026-12-16')
        self.assertEqual(b['document_start'],'2026-08-11')
        self.assertNotEqual(a['issuer_hint'],b['issuer_hint'])

    def test_reindex_preserves_raw_and_mark_history(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/'LED';folder.mkdir()
            data=b'%PDF-fixture'; sha=hashlib.sha256(data).hexdigest()
            (folder/(sha+'.pdf')).write_bytes(data)
            (folder/'versions.json').write_text(json.dumps({ROW['url']:[{'sha256':sha,'format':'.pdf','observed_at':'2026-01-01'}]}))
            (folder/(sha+'.evidence.json')).write_text(json.dumps({'sha256':sha,'pages':[{'text':LED_TITLE}]}))
            row=dict(ROW,sha256=sha)
            for name,rows in [('candidates.csv',[row]),('archive_candidates.csv',[row,dict(row,row='2',item='1.1.2')])]:
                with (root/name).open('w',encoding='utf-8-sig',newline='') as f:
                    w=csv.DictWriter(f,fieldnames=row.keys(),delimiter=';');w.writeheader();w.writerows(rows)
            before=(root/'candidates.csv').read_bytes()
            info=reindex(root);self.assertEqual(info['rows'],2);self.assertEqual(info['archive_only'],1)
            self.assertEqual((root/'candidates.csv').read_bytes(),before)
            self.assertEqual(info['source_integrity'],{'SHA256_OK':2})
            self.assertEqual(info['evidence_status'],{'EVIDENCE_MATCH':2})
            (folder/(sha+'.pdf')).write_bytes(b'tampered')
            info=reindex(root);self.assertEqual(info['source_integrity'],{'HASH_MISMATCH':2})
