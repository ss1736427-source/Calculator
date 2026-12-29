// Run with: node test_ui_contract.js
const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const html=fs.readFileSync(require('node:path').join(__dirname,'Calculator_preview.html'),'utf8');
const script=html.split('<script>')[1].split('</script>')[0];
new vm.Script(script); // syntactic validation without invoking the live browser
const src=script.slice(script.indexOf('function flightRows()'),script.indexOf('function metrics('));
const r={airport:'VVO',label:'Сбор за взлет-посадку',rate_kind:'NUMERIC',unit_code_hint:'MTOW_TONNE',rate:'128.50',currency:'RUB',vat:'EXCLUDED'};
const rows=[r,{...r,extraction_method:'OCR_GRID'},{...r,document_scope_hint:'NON_OPERATOR'},{...r,archive_only:'True'},{...r,role:'INCLUDED_COMPONENT'}];
const selected=vm.runInNewContext(src+'\nflightRows()',{$:()=>({value:''}),rows});
assert.equal(selected.length,1);
assert.equal(selected[0],r);
console.log('PASS: native test row allowed; OCR, non-operator, archive and included component excluded');
