const assert=require('node:assert/strict');
const E=require('./tariff_engine');
const q={airport:'LED',date:'2026-12-29',route:'DOMESTIC_MOSCOW',consumer:'RUSSIAN_OPERATOR',services:['LANDING'],mass:'78',pax:'100',hours:'3',terminal:'B'};
const seed={airport:'LED',sha256:'sha1',catalog_id:'a',variant_id:'variant',revision_series:'series',series_basis:'EXPLICIT_CONTEXT',
document_start:'2026-01-01',document_end:'UNKNOWN',document_consumer:'RUSSIAN_OPERATOR',document_route:'DOMESTIC_MOSCOW',consumer_scope:'RUSSIAN_OPERATOR',route_scope:'DOMESTIC_MOSCOW',
effective_from:'2026-01-01',effective_to:'UNKNOWN',source_integrity:'SHA256_OK',evidence_status:'EVIDENCE_MATCH',rate_kind:'NUMERIC',rate:'686.50',unit_code:'MTOW_TONNE',service_code:'LANDING',currency:'RUB',vat:'EXCLUDED',role:'UNRESOLVED',label:'Сбор за взлёт-посадку',archive_only:'False'};
let tests=0;
function test(name,fn){fn();tests++;console.log('PASS',name)}
const newer={...seed,sha256:'sha2',catalog_id:'b',document_start:'2027-01-01',effective_from:'2027-01-01',rate:'751.10'};
test('date picks earlier before future start',()=>assert.deepEqual(E.plan([seed,newer],q).groups[0].candidates.map(x=>x.row.catalog_id),['a']));
test('date picks new edition at start',()=>assert.deepEqual(E.plan([seed,newer],{...q,date:'2027-01-01'}).groups[0].candidates.map(x=>x.row.catalog_id),['b']));
test('route partition remains separate',()=>assert.equal(E.plan([seed,{...newer,revision_series:'international',document_route:'INTERNATIONAL',route_scope:'INTERNATIONAL',document_start:'2026-01-01',effective_from:'2026-01-01'}],q).groups[0].candidates.length,1));
test('same-day duplicate edition is ambiguous',()=>assert.equal(E.plan([seed,{...seed,sha256:'sha2',catalog_id:'b'}],q).groups[0].state,'BLOCKED'));
test('unknown edition date blocks competing series',()=>assert.equal(E.plan([seed,{...seed,sha256:'sha2',catalog_id:'b',document_start:'UNKNOWN'}],q).groups[0].state,'BLOCKED'));
test('expired newer edition never falls back to older',()=>assert.equal(E.plan([seed,{...newer,document_end:'2027-01-02'}],{...q,date:'2027-01-03'}).groups[0].state,'BLOCKED'));
test('new edition with removed service does not revive old row',()=>assert.equal(E.plan([seed,{...newer,service_code:'SECURITY'}],{...q,date:'2027-01-01'}).groups[0].state,'BLOCKED'));
test('alternative variants require manual choice',()=>assert.equal(E.plan([seed,{...seed,catalog_id:'alt',variant_id:'alt'}],q).groups[0].suggested,null));
test('two alternatives are not summed',()=>assert.deepEqual(E.quote([seed,{...seed,catalog_id:'alt',variant_id:'alt'}],q,['a','alt'],true).errors,['DUPLICATE_SERVICE']));
test('duplicate ID blocked',()=>assert.deepEqual(E.quote([seed],q,['a','a'],true).errors,['DUPLICATE_SELECTION']));
test('explicit test confirmation',()=>assert.equal(E.quote([seed],q,['a'],false).status,'BLOCKED'));
test('exact arithmetic',()=>assert.deepEqual(E.quote([seed],q,['a'],true).totals,[{key:'RUB / EXCLUDED',amount:'53547.00'}]));
test('half-up cents',()=>assert.equal(E.quote([{...seed,rate:'1.005'}],{...q,mass:'1'},['a'],true).lines[0].amount,'1.01'));
test('invalid quantity is blocked',()=>assert.equal(E.quote([seed],{...q,mass:'-1'},['a'],true).status,'BLOCKED'));
test('included component excluded',()=>assert.equal(E.plan([{...seed,role:'INCLUDED_COMPONENT'}],q).groups[0].state,'BLOCKED'));
test('OCR excluded',()=>assert.equal(E.plan([{...seed,extraction_method:'OCR_GRID'}],q).groups[0].state,'BLOCKED'));
test('confirmed VVO rates stay within the passenger-airplane test profile',()=>{
  const base={...seed,airport:'VVO',document_route:'UNKNOWN',route_scope:'UNKNOWN',revision_series:'vvo',variant_id:'vvo',
    catalog_id:'vvo-landing',sha256:'vvo-sha',extraction_method:'OCR_GRID',ocr_verified:true,vvo_rule:'AIRPLANE_OVER_12',rate:'514.00'};
  const parking={...base,catalog_id:'vvo-parking',service_code:'PARKING',rate_kind:'PERCENT',unit_code:'PERCENT',rate:'5',vvo_rule:'PASSENGER_AIRPLANE_PARKING'};
  const adult={...base,catalog_id:'vvo-adult',service_code:'PASSENGER_HANDLING',unit_code:'PASSENGER',rate:'292.00',vvo_rule:'DOMESTIC_ADULT'};
  const query={...q,airport:'VVO',route:'DOMESTIC_EXCEPT_MOSCOW',mass:'250',pax:'250',hours:'1',vvoStandard:true,vvoAdultOnly:true,services:['LANDING','PARKING','PASSENGER_HANDLING']};
  const items=[base,parking,adult], ids=items.map(r=>r.catalog_id);
  assert.equal(E.plan([{...base,ocr_verified:false,rate_check:'MATCH'}],query).groups[0].candidates.length,0);
  assert.equal(E.plan([{...base,rate_check:'CONFLICT'}],query).groups[0].candidates.length,0);
  assert.equal(E.plan(items,{...query,vvoStandard:false}).groups[0].candidates.length,0);
  assert.equal(E.plan(items,{...query,mass:'12'}).groups[0].candidates.length,0);
  assert.equal(E.plan(items,{...query,vvoAdultOnly:false}).groups[2].candidates.length,0);
  const result=E.quote(items,query,ids,true);
  assert.equal(result.status,'TEST_VERIFIED');
  assert.equal(result.publication,'BLOCKED');
  assert.deepEqual(result.lines.map(r=>r.amount),['128500.00','0.00','73000.00']);
  assert.equal(E.quote(items,{...query,hours:'4'},ids,true).lines[1].amount,'6425.00');
  assert.equal(E.quote(items,query,[parking.catalog_id],true).blocked[1].reason,'VVO_PARKING_REQUIRES_LANDING');
});
test('Moscow to Petersburg cannot be planned through Vladivostok',()=>{
  assert.deepEqual(E.plan([],{...q,airport:'VVO'}).errors,['ROUTE_AIRPORT_MISMATCH']);
  assert.deepEqual(E.plan([],{...q,airport:'VVO',route:'DOMESTIC_EXCEPT_MOSCOW'}).errors,[]);
  assert.ok(E.routesForAirport('LED').includes('DOMESTIC_MOSCOW'));
});
test('archive excluded',()=>assert.equal(E.plan([{...seed,archive_only:'True'}],q).groups[0].state,'BLOCKED'));
test('nonoperator excluded',()=>assert.equal(E.plan([{...seed,consumer_scope:'NON_OPERATOR'}],q).groups[0].state,'BLOCKED'));
test('source integrity and evidence required',()=>{for(const r of [{...seed,source_integrity:'HASH_MISMATCH'},{...seed,evidence_status:'EVIDENCE_UNAVAILABLE'}])assert.equal(E.plan([r],q).groups[0].state,'BLOCKED')});
test('unknown starts blocked',()=>assert.equal(E.plan([{...seed,effective_from:'UNKNOWN'}],q).groups[0].state,'BLOCKED'));
test('terminal match',()=>assert.equal(E.plan([{...seed,terminal_hint:'C'}],q).groups[0].state,'BLOCKED'));
test('one requested service missing => partial and no silent zero',()=>{const r=E.quote([seed],{...q,services:['LANDING','SECURITY']},['a'],true);assert.equal(r.status,'PARTIAL');assert.equal(r.blocked[0].service,'SECURITY')});
test('VAT and currency amounts not combined',()=>{const sec={...seed,catalog_id:'c',service_code:'SECURITY',rate:'10',currency:'USD',vat:'INCLUDED'};const r=E.quote([seed,sec],{...q,services:['LANDING','SECURITY']},['a','c'],true);assert.equal(r.totals.length,2)});
test('included parking prevents additive hourly charge',()=>{const p={...seed,catalog_id:'p',service_code:'PARKING',rate:'10',unit_code:'HOUR'};const r=E.quote([{...seed,label:'взлёт-посадка (включая стоянку)'},p],{...q,services:['LANDING','PARKING']},['a','p'],true);assert.equal(r.blocked[0].reason,'PARKING_OVERLAP_REVIEW')});
test('exact variant history only',()=>{const c=E.compare([seed,newer]);assert.equal(c.length,1);assert.equal(c[0].delta,'64.60');assert.equal(E.compare([seed,{...newer,variant_id:'other'}]).length,0)});
test('historical same-day collision excluded',()=>assert.equal(E.compare([seed,newer,{...newer,sha256:'sha3'}]).length,0));
test('invalid civil date rejected',()=>assert.ok(E.plan([seed],{...q,date:'2026-02-30'}).errors.includes('DATE_REQUIRED')));
test('fractional rate change is not rounded away',()=>assert.equal(E.compare([{...seed,rate:'1.000'},{...newer,rate:'1.001'}])[0].delta,'0.001'));
test('price conflict blocked rather than silently selected',()=>{const p=E.plan([{...seed,price_conflict:'True'}],q).groups[0];assert.equal(p.state,'BLOCKED');assert.ok(p.rejected[0].reasons.includes('PRICE_CONFLICT'))});
test('unlinked manual document never eligible for quote or history',()=>{const r={...seed,acquisition:'MANUAL_IMPORT',source_url_status:'UNCONFIRMED',url:''};const p=E.plan([r],q).groups[0];assert.equal(p.state,'BLOCKED');assert.ok(p.rejected[0].reasons.includes('SOURCE_URL_UNKNOWN'));assert.equal(E.compare([r,newer]).length,0)});
test('row binding failure blocks calculation and history',()=>{const bad={...seed,evidence_status:'EVIDENCE_ROW_MISMATCH',row_evidence_status:'ROW_MISMATCH'};assert.equal(E.plan([bad],q).groups[0].state,'BLOCKED');assert.equal(E.compare([bad,newer]).length,0)});
test('international observations cannot enter a test quote or price history',()=>{
  for (const extraction_method of ['INTL_HTML','INTL_PDF','INTL_TABLE']){
    const row={...seed,extraction_method};
    const g=E.plan([row],q).groups[0];
    assert.equal(g.state,'BLOCKED');
    assert(g.rejected[0].reasons.includes('INTL_REVIEW'));
    assert.equal(E.compare([row,newer]).length,0);
  }
});
console.log(tests+' engine tests PASS');
