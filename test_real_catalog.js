/* Run against the user's local catalog, not packaged source data:
   node test_real_catalog.js ../output/catalog.csv */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const html=fs.readFileSync(path.join(__dirname,'Calculator_preview.html'),'utf8');
const scripts=[...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
const nodes=new Map();
function node(id){if(!nodes.has(id))nodes.set(id,{value:'',checked:false,innerHTML:'',textContent:'',querySelectorAll:()=>[],addEventListener:()=>{},prepend:()=>{}});return nodes.get(id)}
let checked=[];
const document={getElementById:node,querySelectorAll:s=>s==='[data-catalog]:checked'?checked:[],querySelector:()=>node('article'),createElement:()=>node('created')};
const ctx=vm.createContext({document,location:{protocol:'file:'},console,URL,alert:x=>{throw Error(x)}});
for(const s of scripts)vm.runInContext(s,ctx);
ctx.source=fs.readFileSync(process.argv[2],'utf8');
vm.runInContext("setRows(csv(source),false);tab=4;render()",ctx);
const data=vm.runInContext('rows',ctx);
assert.equal(data.length,1272);assert.ok(data.every(r=>r.source_integrity==='SHA256_OK'));
const cases=[
 ['2026-12-29','DOMESTIC_MOSCOW','1044-2026','686.50','53547.00'],
 ['2027-01-01','DOMESTIC_MOSCOW','1067-2027','751.10','58585.80'],
 ['2026-12-29','DOMESTIC_EXCEPT_MOSCOW','1059-2026','482.00','37596.00'],
 ['2027-01-01','INTERNATIONAL','1068-2027','751.10','58585.80']
];
for(const [date,route,edition,rate,amount] of cases){
 node('airport').value='LED';node('date').value=date;ctx.route=route;
 vm.runInContext("flight={route,consumer:'RUSSIAN_OPERATOR',terminal:'',mass:'78',pax:'',hours:'',services:['LANDING']};render();renderPlan()",ctx);
 const p=vm.runInContext('currentPlan',ctx);const group=p.groups[0];
 assert.equal(group.candidates.length,3);assert.equal(group.suggested,null);
 assert.ok(group.candidates.every(x=>x.row.document_number_hint===edition));
 const selected=group.candidates.find(c=>c.row.item==='1.1.1').row;
 assert.equal(selected.rate,rate);
 checked=[{dataset:{catalog:selected.catalog_id}}];node('confirmTest').checked=true;node('compute').onclick();
 assert.ok(node('result').innerHTML.includes(amount));assert.ok(node('result').innerHTML.includes('TEST_VERIFIED'));
 console.log('PASS',date,route,edition,rate,amount);
}
vm.runInContext("tab=3;render()",ctx);
assert.equal(vm.runInContext("Engine.compare(rows).length",ctx),20);
console.log('PASS 20 comparable transitions in actual catalog; standalone UI script executed in DOM test harness');
// The two rates in the actual DME file are distinct recipient groups, not duplicate tariffs.
const passes=data.filter(r=>r.airport==='DME'&&r.label==='Постоянный личный пропуск');
assert.equal(JSON.stringify(passes.map(r=>[r.rate,r.customer_category,r.effective_from]).sort()),JSON.stringify([['5100.00','GOVERNMENT','2026-01-01'],['5900.00','THIRD_PARTY','2026-01-01']]));
assert.ok(passes.every(r=>!r.price_conflict));
node('airport').value='DME';node('search').value='Постоянный личный пропуск';
vm.runInContext("tab=1;render()",ctx);
const tariffHtml=node('view').innerHTML;
assert.ok(tariffHtml.includes('Сторонние контрагенты')&&tariffHtml.includes('Государственные учреждения'));
assert.ok(tariffHtml.includes('01.01.2026')&&!tariffHtml.includes('Дата действия: UNKNOWN'));
console.log('PASS DME actual two customer categories, dates and grouped tariff card');
ctx.idx=JSON.parse(fs.readFileSync(path.join(path.dirname(process.argv[2]),'archive_index.json'),'utf8'));
ctx.rpt=JSON.parse(fs.readFileSync(path.join(path.dirname(process.argv[2]),'report.json'),'utf8'));
vm.runInContext("report={...rpt,archive_index:idx};tab=2;render()",ctx);
assert.ok(node('view').innerHTML.includes('Извлечь историю OFFLINE')&&node('view').innerHTML.includes('SHA-256'));
vm.runInContext("tab=5;render()",ctx);
assert.ok(node('view').innerHTML.includes('Источники и журнал')&&node('view').innerHTML.includes('VVO'));
console.log('PASS actual archive journal and compact source cards');
node('search').value='';
vm.runInContext("$('demo').onclick();renderPlan()",ctx);
const p=vm.runInContext('currentPlan',ctx);checked=p.groups.map(g=>({dataset:{catalog:g.suggested}}));node('confirmTest').checked=true;node('compute').onclick();
assert.ok(node('result').innerHTML.includes('72930.00'));
console.log('PASS demo 620 × 78 + 315 × 78 = 72930.00');
// Missing requested services are represented in top chips, not empty rate cards.
node('airport').value='SVO';node('date').value='2026-12-29';
vm.runInContext("flight={route:'INTERNATIONAL',consumer:'RUSSIAN_OPERATOR',terminal:'B',mass:'65',pax:'152',hours:'1',services:['LANDING','SECURITY','TERMINAL','PASSENGER_HANDLING','PARKING']};demo=false;setRows(csv(source),false);tab=4;render();renderPlan()",ctx);
const vvoPlan=vm.runInContext('currentPlan',ctx);
const absent=vvoPlan.groups.filter(g=>!g.candidates.length);
assert.ok(absent.length>0);
for(const g of absent)assert.equal(node('serviceStatus-'+g.service).textContent,'Нет ставки');
const planHtml=node('ratePlan').innerHTML;
assert.equal((planHtml.match(/class="plan-group"/g)||[]).length,vvoPlan.groups.length-absent.length);
assert.ok(planHtml.indexOf('id="result"')<planHtml.indexOf('class="plan-grid"'));
checked=vvoPlan.groups.filter(g=>g.candidates.length).map(g=>({dataset:{catalog:g.candidates[0].row.catalog_id}}));node('confirmTest').checked=true;node('compute').onclick();
assert.ok(node('result').innerHTML.includes('PARTIAL'));
assert.ok(node('result').innerHTML.includes('Неполная сумма'));
assert.ok(node('serviceStatus-LANDING').textContent.includes('RUB'));
assert.equal(node('serviceStatus-'+absent[0].service).textContent,'Нет ставки');
console.log('PASS missing rate cards hidden, top result and service amount; PARTIAL preserved');
ctx.config=JSON.parse(fs.readFileSync(path.join(__dirname,'sources.json'),'utf8'));
vm.runInContext("report={configured_sources:config,ocr_status:{available:false,engine:true,languages:false}};manualAirport='VVO';tab=5;render()",ctx);
assert.ok(node('view').innerHTML.includes('Сохранить и распознать'));
assert.ok(node('view').innerHTML.includes('aotv.aerovlad.ru'));
assert.ok(node('view').innerHTML.includes('rus/eng'));
assert.ok(node('view').innerHTML.includes('data-manual-url'));
assert.ok(node('view').innerHTML.includes('Ссылка на источник (необязательно)'));
assert.ok(node('view').innerHTML.includes('Обработать сохранённые OFFLINE'));
console.log('PASS official links, manual original upload and OCR diagnostic');
