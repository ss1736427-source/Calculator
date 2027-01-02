/* Dynamic source-heading navigation, independent of price calculations.
   Optionally pass real catalog.csv files for a lossless reachability check. */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const html=fs.readFileSync(path.join(__dirname,'Calculator_preview.html'),'utf8');
const scripts=[...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
const nodes=new Map();
const el=id=>{if(!nodes.has(id))nodes.set(id,{value:'',innerHTML:'',textContent:'',disabled:false,hidden:false,prepend(){},click(){},addEventListener(){}});return nodes.get(id)};
const document={getElementById:el,createElement:()=>el('created'),querySelector:()=>el('article'),querySelectorAll:()=>[]};
const ctx=vm.createContext({document,location:{protocol:'file:'},console,URL,alert:x=>{throw Error(x)}});
const get=s=>vm.runInContext(s,ctx);
scripts.forEach(get);
const heading='Обслуживание пассажиров',child=heading+' / Для убывающих';
const seed={airport:'VVO',context:heading,label:'Взрослый пассажир',item:'1.1',rate:'200',currency:'RUB',effective_from:'2026-01-01',effective_to:'UNKNOWN',extraction_method:'OCR_GRID',label_status:'AGREED',source_integrity:'SHA256_OK',evidence_status:'EVIDENCE_MATCH',row_evidence_status:'ROW_MATCH'};
ctx.fixture=[seed,{...seed,rate:'250',item:'1.2',effective_from:'2027-01-01',row_note:'Сноска 2',label:' взрослый   пассажир '},
  {...seed,context:child,item:'1.3',label:'Детский пассажир',rate:'100'},
  {...seed,context:'',item:'2',label:'Отдельная услуга'},
  {...seed,context:'UNKNOWN',item:'3',label:'Неизвестный раздел'},
  {...seed,context:'Обслуживание пассажиров / Passenger service',item:'4',label:'Transfer / Трансфер',label_status:'CHECK'},
  {...seed,context:'Landing fees / Landing Charges',item:'5',label:'Landing'},
  {...seed,context:'<img onerror=alert()>',item:'6',label:'<b>Услуга</b>'},
  {...seed,airport:'LED',context:heading,item:'1.1',label:'Взрослый пассажир',rate:'555'},
  {...seed,airport:'TLL',context:'Landing fees / Landing Charges',label:'Landing',currency:'EUR'},
  {...seed,context:'Старая услуга',label:'Архив',item:'7',archive_only:'True'}].map((r,i)=>({...r,catalog_id:String(i+1)}));
const selected=()=>get('serviceChoice');
const key=(kind,a,h='',n='')=>JSON.stringify([kind,a,h.toLowerCase(),n.toLowerCase()]);
const select=k=>{el('serviceSelect').value=k;el('serviceSelect').onchange()};
const count=()=>Number(el('view').innerHTML.match(/\/ (\d+) записей/)[1]);
get("setRows(fixture,false);tab=1;render()");
el('airport').value='VVO';el('airport').onchange();
assert.equal(count(),8);
assert.match(el('serviceSelect').innerHTML,/Разделы прейскурантов/);
assert.match(el('serviceSelect').innerHTML,/Без заголовка в источнике/);
assert.doesNotMatch(el('serviceSelect').innerHTML,/LED · |TLL · /);
assert.doesNotMatch(el('serviceSelect').innerHTML,/<img|<b>Услуга<\/b>/);
assert.doesNotMatch(el('serviceSelect').innerHTML,/Старая услуга/);
const before=JSON.stringify(get('rows'));
select(key('heading','VVO',heading));assert.equal(count(),4);
assert.match(el('view').innerHTML,/Детский пассажир/);
assert.match(el('view').innerHTML,/Transfer \/ Трансфер/);
assert.doesNotMatch(el('view').innerHTML,/555,00 RUB/);
select(key('service','VVO',heading,'Взрослый пассажир'));assert.equal(count(),2);
assert.match(el('view').innerHTML,/200,00 RUB/);
assert.match(el('view').innerHTML,/250,00 RUB/);
el('search').value='1.2';el('search').oninput();assert.equal(count(),1);
assert.match(el('view').innerHTML,/Сноска 2/);
select(key('heading','VVO',heading));assert.equal(el('search').value,'');assert.equal(count(),4);
el('date').value='2026-06-01';get("tariffFilter='ondate';render()");assert.equal(count(),3);
assert.equal(selected(),key('heading','VVO',heading));
get("tariffFilter='labels';render()");assert.equal(count(),1);
assert.match(el('view').innerHTML,/Текст OCR/);
get("tariffFilter='older';render()");assert.equal(count(),1);assert.equal(selected(),'');
assert.match(el('view').innerHTML,/Архив/);
get("tariffFilter='all';render()");
select(key('service','VVO','','Отдельная услуга'));assert.equal(count(),1);
assert.equal(JSON.stringify(get('rows')),before,'Navigation must not mutate evidence or rates');
el('airport').value='LED';el('airport').onchange();assert.equal(count(),1);assert.equal(selected(),'');
assert.doesNotMatch(el('serviceSelect').innerHTML,/Детский пассажир/);
el('airport').value='';el('airport').onchange();assert.equal(count(),11);
assert.match(el('serviceSelect').innerHTML,/LED · Обслуживание пассажиров/);
assert.match(el('serviceSelect').innerHTML,/TLL · Landing fees/);
select(key('heading','LED',heading));assert.equal(count(),1);
get("tab=6;render()");assert.equal(el('serviceSelect').hidden,true);
assert.match(el('view').innerHTML,/Сохранены без изменений<\/small><div class="rate">11/);
get("tab=1;render()");assert.equal(el('serviceSelect').hidden,true);assert.equal(count(),1);
get("setRows(fixture.filter(r=>r.airport!=='LED'),false)");assert.equal(selected(),'');assert.equal(count(),10);
el('airport').value='SVO';el('airport').onchange();assert.equal(count(),0);assert.equal(el('serviceSelect').disabled,true);
assert.doesNotMatch(el('view').innerHTML,/Карточка тарифа/);
console.log('PASS: source headings, descendants, bilingual labels, variants, search, OCR/period/archive filters, airport switching, empty and refreshed catalog, escaped labels, isolation from other tabs');
for(const filename of process.argv.slice(2)){
  ctx.source=fs.readFileSync(filename,'utf8');
  const summary=get(`(()=>{
    const input=csv(source),menu=serviceMenu(input,true),seen=new Set();
    for(const g of menu.groups)for(const l of g.sortedLeaves)for(const r of l.records)seen.add(r);
    const same=seen.size===input.length&&input.every(r=>seen.has(r));
    const airports=[...new Set(input.map(r=>r.airport))];
    const scoped=airports.every(a=>{const sub=input.filter(r=>r.airport===a);const m=serviceMenu(sub,false);
      return [...m.choices.values()].every(v=>[...v.records].every(r=>r.airport===a))&&
        new Set(m.groups.flatMap(g=>g.sortedLeaves.flatMap(l=>[...l.records]))).size===sub.length});
    return {rows:input.length,headings:menu.groups.filter(g=>g.h).length,leaves:menu.groups.reduce((n,g)=>n+g.leaves.size,0),airports,same,scoped};
  })()`);
  assert.ok(summary.same&&summary.scoped,filename);
  console.log('PASS real catalog',path.basename(path.dirname(filename)),JSON.stringify(summary));
}


// New cascade: every original record remains individually reachable; never
// combine same-number items or notes from different airports or documents.
get("tariffFilter='current';setRows(fixture,false);tab=1;render()");
el('airport').value='VVO';el('airport').onchange();
assert.equal(get(`(()=>{const tree=cascadeTree(tariffScope(airportRows()));const visit=n=>n.row?[n.row]:n.children.flatMap(visit);const all=tree.flatMap(visit);return all.length===8&&all.every(r=>r.airport==='VVO')})()`),true);
assert.equal(get(`(()=>{let a={airport:'VVO',sha256:'A',item:'1.1',label:'A',row_note:'см. п. 2.1'},b={airport:'VVO',sha256:'A',item:'2.1',label:'B'},c={...b,sha256:'B'},d={...b,airport:'LED'};rows=[a,b,c,d];return relatedTariffs(a).length===1&&relatedTariffs(a)[0]===b})()`),true);
assert.equal(get(`(()=>{const a={airport:'VVO',sha256:'A',item:'1',label:'A',context:'Раздел'},b={...a,sha256:'B'};return cascadeTree([a,b]).length===2})()`),true);
assert.equal(el('serviceSelect').hidden,true);
console.log('PASS: airport isolation, individual leaves, separate original documents, explicit same-document references, hidden legacy selector');
