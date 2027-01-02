/* Exercise the actual embedded UI functions with a small DOM and HTTP mock.
   Layout and native browser interaction require a separate Windows test. */
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(path.join(__dirname,'Calculator_preview.html'),'utf8');
const scripts=[...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
const nodes=new Map();
const el=id=>{if(!nodes.has(id))nodes.set(id,{value:'',textContent:'',innerHTML:'',disabled:false,prepend(){},click(){},addEventListener(){}});return nodes.get(id)};
const document={getElementById:el,createElement:()=>el('new-div'),querySelector:()=>el('article'),querySelectorAll:()=>[]};
let running=true,statusCalls=0,results=0,failOnce=true,empty=false;const posts=[];
const report={configured_sources:[{id:'VVO',name:'Владивосток',scope:'Test'},{id:'DME',name:'Домодедово',scope:'Test'}],sources:[{airport:'VVO',events:[{state:'UNCHANGED',url:'https://example.com/tariff.pdf',extraction_cache:'HIT'},{state:'UNCHANGED',url:'https://example.com/training.pdf',sha256:'training',document_scope_review:{status:'OUT_OF_FLIGHT_SCOPE',label:'Учебный центр',document_number:'731'}}],queue_remaining:0}],run_status:'PARTIAL',vvo_ocr_reviews:[]};
const response=(body,status=200)=>({ok:status<300,status,json:async()=>body});
const fetch=async url=>{
  if(url==='/api/status'){
    statusCalls++;
    if(failOnce&&statusCalls===2){failOnce=false;return response({},503)}
    const s={running,snapshot_rows:empty?0:1,snapshot_revision:empty?3:running?1:2,recovery_attempts:empty?1:0,mode:'online',airport:'VVO',phase:'COLLECTION',elapsed_seconds:14,exit_code:running?null:3};
    if(statusCalls%3===0)running=false;
    return response(s);
  }
  if(url==='/api/results'){results++;return response({revision:empty?3:running?1:2,published_at:1800000000,csv:'airport;label;rate;calculable\n'+(empty?'':'VVO;fixture;100;False\n'),report})}
  if(url.startsWith('/api/run/')){posts.push(url);running=true;return response({started:true},202)}
  throw Error('Unexpected request '+url);
};
const context=vm.createContext({document,location:{protocol:'http:'},fetch,URL,console,setTimeout:f=>setTimeout(f,1),alert:m=>{throw Error(m)}});
const get=code=>vm.runInContext(code,context);
(async()=>{
  scripts.forEach(s=>get(s));
  assert.equal(el('online').disabled,true);
  await new Promise(r=>setTimeout(r,0));
  assert.equal(get('rawRows.length'),1,'previous catalogue available before completion');
  assert.equal(get('jobRunning'),true);
  await get('jobPoll');
  assert.equal(results,2,'load previous snapshot immediately, then refresh after publication');
  assert(statusCalls>=4,'transient status error should recover');
  assert.equal(el('online').disabled,false);
  el('airport').value='VVO';el('airport').onchange();
  assert.match(el('online').textContent,/VVO/);
  await el('online').onclick();
  assert.equal(posts[0],'/api/run/online?airport=VVO');
  get('tab=5;render()');
  assert.match(el('view').innerHTML,/Кэш извлечения/);
  assert.match(el('view').innerHTML,/Повтор OCR: позиции \/ цены<\/dt><dd>—<\/dd>/);
  assert.equal(get("numericRecoverySummary([{sha256:'a',issues:[{page:1,numeric_attempts:5,recovered_items:2,recovered_amounts:1}]},{sha256:'a',issues:[{page:1,numeric_attempts:5,recovered_items:2,recovered_amounts:1}]},{sha256:'b',issues:[{page:1,numeric_attempts:1,recovered_items:1,recovered_amounts:0}]}])"),'3 / 1');
  assert.match(get("issuesSummary([{issue:'OCR_GRID_REVIEW_REQUIRED',page:1,candidates:3,numeric_attempts:2,recovered_items:1,recovered_amounts:1}])"),/восстановлено позиций: 1 · уточнено цен: 1/);
  assert.match(el('view').innerHTML,/Вне расчёта рейса<\/dt><dd>1<\/dd>/);
  assert.match(el('view').innerHTML,/Вне расчёта рейса · Учебный центр · №731/);
  assert.match(el('view').innerHTML,/Последний отчёт включает аэропорт/);
  assert.match(el('view').innerHTML,/Последний отчёт не включает аэропорт/);
  assert.equal(get("rowEvidence({source_integrity:'SHA256_OK',evidence_status:'EVIDENCE_MATCH',row_evidence_status:'ROW_MATCH'})[0]"),'Данные сохранены без изменений');
  assert.match(get("rowEvidence({source_integrity:'SHA256_OK',evidence_status:'EVIDENCE_MATCH',row_evidence_status:'LEGACY_DOCUMENT_ONLY'})[0]"),/Строка не проверена/);
  assert.match(get("rowEvidence({source_integrity:'SHA256_OK',evidence_status:'EVIDENCE_ROW_MISMATCH',row_evidence_status:'ROW_MISMATCH'})[0]"),/Ошибка связи/);
  assert.match(get("let oldOrigin=dataOrigin;dataOrigin='Импорт CSV';let msg=rowEvidence({row_evidence_status:'ROW_MATCH'})[0];dataOrigin=oldOrigin;msg"),/проверка оригинала недоступна/);
  const scan={extraction_method:'OCR_GRID',airport:'VVO',label:'за 1 пассажира',item:'1.1.1',context:'Для убывающих',row_note:'Сноска 2 · стр. 13. Период мероприятий.',label_status:'CHECK'};
  context.scan=scan;
  assert.equal(get("tariffGroups([scan,{...scan,item:'1.1.3'},{...scan,context:'Для прибывающих'}, {...scan,row_note:''},{...scan}]).length"),4);
  assert.match(get('scanScope(scan)'),/1.1.1 · Для убывающих · Сноска 2/);
  assert.match(get('scanScope(scan,true)'),/Период мероприятий/);
  assert.match(get('labelPreview(scan)'),/Разночтение/);
  assert.doesNotMatch(get('labelPreview(scan)'),/img/);
  assert.match(get("labelPreview({...scan,source_integrity:'SHA256_OK',evidence_status:'EVIDENCE_MATCH',row_evidence_status:'ROW_MATCH',sha256:'f'.repeat(64),page:1,row:7})"),/label.png.*page=1.*row=7/);
  assert.equal(get("labelWarning({...scan,label_status:'UNCHECKED'})"),'Название не перепроверено');
  assert.equal(get("labelWarning({...scan,label_status:'AGREED'})"),'');
  assert.match(get("labelWarning({...scan,label_status:'AGREED',currency:'USD',unit:'fae Cran ee рег hour'})"),/Проверить единицу/);
  assert.equal(get("labelWarning({...scan,label_status:'AGREED',currency:'USD',unit:'долларов США/пасс/час / USD per PAX per hour'})"),'');
  assert.match(get("unitDetail({...scan,currency:'USD',unit:'<img>'})"),/Единица требует сверки/);
  assert.doesNotMatch(get("scanScope({...scan,context:'<img onerror=alert()>'},true)"),/<img/);
  assert.equal(get("displayRate({rate:'123456789012345.12345678',currency:'EUR'})"),'123\u00a0456\u00a0789\u00a0012\u00a0345,12345678 EUR');
  assert.equal(get("displayRate({rate:'',rate_raw:'1 732.65',currency:'RUB',extraction_method:'OCR_GRID',rate_kind:'OCR_UNCERTAIN'})"),'1732,65 RUB');
  assert.equal(get("serviceLabel({label:\"'- базовый\",context:'Взлёт-посадка'})"),'Взлёт-посадка · базовый');
  assert.match(get("readingDetail({effective_date:'2026-08-11',note_page:'6',reading_method:'OCR_RETRY',reread_fields:'1,4'})"),/номер · ставка.*11.08.2026.*стр. 6/);
  assert.match(get("readingDetail({reading_method:'REUSED'})"),/сохранённое соответствие/);
  assert.equal(get("mtow('руб./т МВМ')"),'руб./т MTOW');
  el('demo').onclick();
  assert.match(el('foot').textContent,/DEMO/);
  el('demo').onclick();
  assert.equal(el('airport').value,'VVO');
  assert.equal(get('tab'),5);
  assert.match(el('foot').textContent,/Локальный каталог/);
  await new Promise(r=>setTimeout(r,5));
  const live=get('report');
  await el('reportFile').onchange({target:{files:[{text:async()=>JSON.stringify({sources:[{airport:'DME',events:[]}]})}]}});
  assert.equal(get('report'),live);
  assert.match(el('view').innerHTML,/Импортированный отчёт/);
  empty=true;running=true;await get('status()');
  assert.match(el('job').textContent,/Каталог пока пуст/);
  assert.match(el('job').textContent,/Повтор после прерывания/);
  assert.match(el('foot').textContent,/каталог пока пуст/);
  assert.equal(get('rawRows.length'),0);
  console.log('PASS: UI reload/poll retry, scoped ONLINE, source log, DEMO return, report separation (mock DOM/HTTP)');
})().catch(e=>{console.error(e);process.exitCode=1});

