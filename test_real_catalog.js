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
vm.runInContext("$('demo').onclick();renderPlan()",ctx);
const p=vm.runInContext('currentPlan',ctx);checked=p.groups.map(g=>({dataset:{catalog:g.suggested}}));node('confirmTest').checked=true;node('compute').onclick();
assert.ok(node('result').innerHTML.includes('72930.00'));
console.log('PASS demo 620 × 78 + 315 × 78 = 72930.00');
