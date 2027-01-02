/* BlueSky v0.8-dev4. Deterministic TEST-only selection and decimal arithmetic. */
(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;else root.BlueSkyTariff=api;})(typeof globalThis==='object'?globalThis:this,function(){
'use strict';
const U='UNKNOWN';
const SERVICES=['LANDING','SECURITY','TERMINAL','PASSENGER_HANDLING','PARKING'];
const ROUTES=['DOMESTIC_MOSCOW','DOMESTIC_EXCEPT_MOSCOW','INTERNATIONAL'];
const MOSCOW_PETERSBURG_AIRPORTS=new Set(['SVO','VKO','DME','ZIA','LED']);
const routesForAirport=airport=>!airport||MOSCOW_PETERSBURG_AIRPORTS.has(airport)?ROUTES:ROUTES.slice(1);
const CONSUMERS=['RUSSIAN_OPERATOR','FOREIGN_OPERATOR'];
const isTrue=x=>String(x).toLowerCase()==='true';
const known=x=>!!x&&x!==U;
function validDate(x){
  if(typeof x!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(x))return false;
  const d=new Date(x+'T00:00:00Z');return Number.isFinite(d.getTime())&&d.toISOString().slice(0,10)===x;
}
function routeMatches(scope,route){
  return !known(scope)||scope===route||(scope==='DOMESTIC'&&route.startsWith('DOMESTIC_'));
}
function scopeMatches(scope,consumer){return !known(scope)||scope===consumer;}
function validate(q){
  const errors=[];
  if(!/^[A-Z0-9]{3,4}$/.test(q.airport||''))errors.push('AIRPORT_REQUIRED');
  if(!validDate(q.date))errors.push('DATE_REQUIRED');
  if(!ROUTES.includes(q.route))errors.push('ROUTE_REQUIRED');
  else if(!routesForAirport(q.airport).includes(q.route))errors.push('ROUTE_AIRPORT_MISMATCH');
  if(!CONSUMERS.includes(q.consumer))errors.push('CONSUMER_REQUIRED');
  if(!Array.isArray(q.services)||!q.services.length||q.services.some(s=>!SERVICES.includes(s))||new Set(q.services).size!==q.services.length)errors.push('SERVICES_REQUIRED');
  return errors;
}
// This is an edition proposal, not proof that the previous document was repealed.
function editionStates(rows,q){
  const series=new Map(),states=new Map();
  for(const r of rows){
    if(r.airport!==q.airport||!r.sha256||!r.revision_series)continue;
    if(!scopeMatches(r.document_consumer,q.consumer)||!routeMatches(r.document_route,q.route))continue;
    const k=r.revision_series;
    if(!series.has(k))series.set(k,new Map());
    const docs=series.get(k),prev=docs.get(r.sha256);
    if(!prev)docs.set(r.sha256,{start:r.document_start,end:r.document_end,basis:r.series_basis,conflict:false});
    else if(prev.start!==r.document_start||prev.end!==r.document_end||prev.basis!==r.series_basis)prev.conflict=true;
  }
  for(const [key,docs] of series){
    const ordered=[...docs.entries()];
    const reached=ordered.filter(([,d])=>validDate(d.start)&&d.start<=q.date);
    const latest=reached.map(([,d])=>d.start).sort().at(-1);
    const unknown=ordered.filter(([,d])=>!validDate(d.start));
    const sameDay=reached.filter(([,d])=>d.start===latest);
    for(const [sha,d] of ordered){
      let state='CANDIDATE';
      if(d.conflict)state='EDITION_METADATA_CONFLICT';
      else if(validDate(d.start)&&d.start>q.date)state='FUTURE_EDITION';
      else if(ordered.length>1&&(unknown.length||sameDay.length>1))state='EDITION_CONFLICT';
      else if(ordered.length>1&&latest&&d.start!==latest)state='EARLIER_EDITION';
      else if(validDate(d.end)&&d.end<q.date)state='EXPIRED_EDITION';
      states.set(key+'|'+sha,state);
    }
  }
  return states;
}
function decimal(s,maxScale=6){
  const raw=String(s??'').trim();
  if(!/^\d{1,15}(?:[.,]\d{1,6})?$/.test(raw))return null;
  const [whole,fraction='']=raw.replace(',','.').split('.');
  if(fraction.length>maxScale)return null;
  return {n:BigInt(whole+fraction),scale:fraction.length};
}
function cents(a,b){
  const n=a.n*b.n*100n,den=10n**BigInt(a.scale+b.scale);
  return (2n*n+den)/(2n*den);
}
const fmt=n=>(n<0n?'-':'')+(n<0n?-n:n)/100n+'.'+String((n<0n?-n:n)%100n).padStart(2,'0');
const vvoRuleByService={LANDING:'AIRPLANE_OVER_12',SECURITY:'AIRPLANE_OVER_12',TERMINAL:'DOMESTIC_ADULT',PASSENGER_HANDLING:'DOMESTIC_ADULT',PARKING:'PASSENGER_AIRPLANE_PARKING'};
const verifiedVvo=r=>r.airport==='VVO'&&r.extraction_method==='OCR_GRID'&&r.ocr_verified===true&&!!r.vvo_rule&&r.vvo_rule===vvoRuleByService[r.service_code];
function checkRow(r,q,editions){
  const reasons=[],review=[];
  const fail=x=>reasons.push(x);
  if(!r.catalog_id||!r.variant_id||!r.revision_series||!r.sha256)fail('CATALOG_REQUIRED');
  if(r.source_integrity!=='SHA256_OK'&&!(q.demo===true&&r.source_integrity==='DEMO'))fail('SOURCE_NOT_VERIFIED');
  if(r.evidence_status!=='EVIDENCE_MATCH'&&!(q.demo===true&&r.source_integrity==='DEMO'))fail('EVIDENCE_UNAVAILABLE');
  if(r.row_evidence_status==='LEGACY_DOCUMENT_ONLY')review.push('ROW_EVIDENCE_LEGACY');
  if(String(r.extraction_method||'').startsWith('INTL_'))fail('INTL_REVIEW');
  if(isTrue(r.archive_only))fail('ARCHIVE_ONLY');
  if(isTrue(r.price_conflict)||r.rate_check==='CONFLICT')fail('PRICE_CONFLICT');
  const verified=verifiedVvo(r);
  const vvoParking=verified&&r.vvo_rule==='PASSENGER_AIRPLANE_PARKING';
  if(r.extraction_method==='OCR_GRID'&&!verified)fail('OCR_REVIEW');
  if(verified){
    if(q.route!=='DOMESTIC_EXCEPT_MOSCOW'||q.consumer!=='RUSSIAN_OPERATOR')fail('ROUTE_MISMATCH');
    if(q.vvoStandard!==true)fail('VVO_FLIGHT_PROFILE_REQUIRED');
    const mass=decimal(q.mass);
    if(!mass||mass.n<=12n*10n**BigInt(mass.scale)||mass.n%(10n**BigInt(mass.scale)))fail('VVO_AIRPLANE_MASS_REQUIRED');
    if(r.vvo_rule==='DOMESTIC_ADULT'&&q.vvoAdultOnly!==true)fail('VVO_ADULT_PASSENGERS_REQUIRED');
  }
  if(r.acquisition==='MANUAL_IMPORT'){review.push('MANUAL_SOURCE_REVIEW');if(r.source_url_status==='UNCONFIRMED')fail('SOURCE_URL_UNKNOWN')}
  if(r.consumer_scope==='NON_OPERATOR'||r.document_consumer==='NON_OPERATOR')fail('NON_OPERATOR');
  if(!scopeMatches(r.document_consumer,q.consumer)||!scopeMatches(r.consumer_scope,q.consumer))fail('CONSUMER_MISMATCH');
  if(!routeMatches(r.document_route,q.route)||!routeMatches(r.route_scope,q.route))fail('ROUTE_MISMATCH');
  if(r.terminal_hint&&r.terminal_hint!==U&&r.terminal_hint!==q.terminal)fail(q.terminal?'TERMINAL_MISMATCH':'TERMINAL_REQUIRED');
  if(String(r.catalog_issue||'').includes('SCOPE_OR_DATE_CONFLICT'))fail('SCOPE_OR_DATE_CONFLICT');
  if(r.role==='INCLUDED_COMPONENT')fail('INCLUDED_COMPONENT');
  if(r.rate_kind!==(vvoParking?'PERCENT':'NUMERIC')||!decimal(r.rate))fail('FORMULA_OR_INVALID_RATE');
  if(!['MTOW_TONNE','PASSENGER','HOUR','AIRCRAFT'].includes(r.unit_code)&&!(vvoParking&&r.unit_code==='PERCENT'))fail('UNIT_UNSUPPORTED');
  if(!['RUB','USD','EUR'].includes(r.currency)||!['INCLUDED','EXCLUDED'].includes(r.vat))fail('CURRENCY_OR_VAT_UNKNOWN');
  if(!validDate(r.effective_from))fail('START_UNKNOWN');
  else if(r.effective_from>q.date)fail('FUTURE_RATE');
  if(validDate(r.effective_to)&&r.effective_to<q.date)fail('EXPIRED_RATE');
  const ed=editions.get(r.revision_series+'|'+r.sha256);
  if(ed&&ed!=='CANDIDATE')fail(ed);
  if(!known(r.consumer_scope)||!known(r.document_consumer))review.push('CONSUMER_UNCONFIRMED');
  if(!known(r.route_scope)||!known(r.document_route))review.push('ROUTE_UNCONFIRMED');
  if(!validDate(r.effective_to))review.push('END_UNKNOWN');
  if(r.series_basis!=='EXPLICIT_CONTEXT')review.push('SERIES_UNCONFIRMED');
  if(r.conditions||r.row_note||r.context||r.label)review.push('CHECK_ORIGINAL_TERMS');
  return {row:r,reasons:[...new Set(reasons)],review:[...new Set(review)],eligible:reasons.length===0};
}
function plan(rows,q){
  const errors=validate(q);
  if(errors.length)return {errors,groups:[],publication:'BLOCKED'};
  const states=editionStates(rows,q);
  const groups=q.services.map(service=>{
    const candidates=rows.filter(r=>r.airport===q.airport&&r.service_code===service).map(r=>checkRow(r,q,states));
    const possible=candidates.filter(c=>c.eligible);
    // Never automatically choose one of two service alternatives, even if the price is equal.
    const suggested=possible.length===1?possible[0].row.catalog_id:null;
    return {service,candidates:possible,rejected:candidates.filter(c=>!c.eligible),suggested,
      state:possible.length===0?'BLOCKED':suggested?'PROPOSED':'CHOICE_REQUIRED'};
  });
  return {errors:[],groups,publication:'BLOCKED'};
}
function quote(rows,q,selectedIds,confirmed){
  const p=plan(rows,q),lines=[],blocked=[],totals=new Map();
  if(p.errors.length)return {status:'BLOCKED',errors:p.errors,lines,blocked,totals:[],publication:'BLOCKED'};
  if(!confirmed)return {status:'BLOCKED',errors:['TEST_CONFIRMATION_REQUIRED'],lines,blocked,totals:[],publication:'BLOCKED'};
  if(!Array.isArray(selectedIds)||new Set(selectedIds).size!==selectedIds.length)return {status:'BLOCKED',errors:['DUPLICATE_SELECTION'],lines,blocked,totals:[],publication:'BLOCKED'};
  const choices=new Map();
  for(const id of selectedIds){
    const matches=p.groups.flatMap(g=>g.candidates.filter(c=>c.row.catalog_id===id));
    if(matches.length!==1)return {status:'BLOCKED',errors:['SELECTION_NOT_APPLICABLE'],lines,blocked,totals:[],publication:'BLOCKED'};
    const r=matches[0].row;
    if(choices.has(r.service_code))return {status:'BLOCKED',errors:['DUPLICATE_SERVICE'],lines,blocked,totals:[],publication:'BLOCKED'};
    choices.set(r.service_code,r);
  }
  for(const service of q.services){
    const r=choices.get(service);
    if(!r){blocked.push({service,reason:'TARIFF_NOT_SELECTED'});continue;}
    if(verifiedVvo(r)&&r.vvo_rule==='PASSENGER_AIRPLANE_PARKING'){
      const hours=decimal(q.hours),landing=choices.get('LANDING'),mass=decimal(q.mass);
      if(!hours){blocked.push({service,reason:'QUANTITY_INVALID'});continue;}
      if(!landing||!verifiedVvo(landing)||landing.sha256!==r.sha256||!mass){blocked.push({service,reason:'VVO_PARKING_REQUIRES_LANDING'});continue;}
      // Paragraphs 32, 40 and 43 of Order 149. Passenger aircraft in the
      // standard scenario. Subtract the included time and 15 minutes, then
      // round positive billable time to the nearest hour (half up).
      const scale=10n**BigInt(hours.scale),minutes=hours.n*60n-195n*scale;
      const paid=minutes>0n?(minutes+30n*scale)/(60n*scale):0n;
      const landingCents=cents(decimal(landing.rate),mass);
      const amount=cents(decimal(r.rate),{n:landingCents*paid,scale:4});
      const key=r.currency+' / '+r.vat;
      totals.set(key,(totals.get(key)||0n)+amount);
      lines.push({service,id:r.catalog_id,label:r.label,rate:r.rate+'% от сбора за взлёт-посадку',quantity:String(paid)+' оплач. ч',amount:fmt(amount),currency:r.currency,vat:r.vat,url:r.url,page:r.page,document_number:r.document_number_hint,source_hash:r.sha256,effective_from:r.effective_from,effective_to:r.effective_to});
      continue;
    }
    const raw={MTOW_TONNE:q.mass,PASSENGER:q.pax,HOUR:q.hours,AIRCRAFT:'1'}[r.unit_code];
    let qty=decimal(raw),quantityLabel=String(raw??'');
    if(!qty||(r.unit_code==='MTOW_TONNE'&&qty.n===0n)||(r.unit_code==='PASSENGER'&&qty.n%(10n**BigInt(qty.scale))!==0n)){blocked.push({service,reason:'QUANTITY_INVALID'});continue;}
    // Over-time parking cannot be blindly multiplied by total parking if the landing charge includes it.
    if(service==='PARKING'&&choices.has('LANDING')){
      const landing=choices.get('LANDING');
      if(/стоянк|parking/i.test((landing.label||'')+' '+(landing.context||'')+' '+(landing.row_note||''))){
        blocked.push({service,reason:'PARKING_OVERLAP_REVIEW'});continue;
      }
    }
    const value=cents(decimal(r.rate),qty),key=r.currency+' / '+r.vat;
    totals.set(key,(totals.get(key)||0n)+value);
    lines.push({service,id:r.catalog_id,label:r.label,rate:r.rate,quantity:quantityLabel,amount:fmt(value),currency:r.currency,vat:r.vat,url:r.url,page:r.page,
      document_number:r.document_number_hint,source_hash:r.sha256,effective_from:r.effective_from,effective_to:r.effective_to});
  }
  return {status:blocked.length?(lines.length?'PARTIAL':'BLOCKED'):'TEST_VERIFIED',errors:[],lines,blocked,
    totals:[...totals].map(([key,v])=>({key,amount:fmt(v)})),publication:'BLOCKED'};
}
function exactDelta(x,y){
  const scale=Math.max(x.scale,y.scale,2),n=y.n*10n**BigInt(scale-y.scale)-x.n*10n**BigInt(scale-x.scale);
  const digits=String(n<0n?-n:n).padStart(scale+1,'0');
  return (n<0n?'-':'')+digits.slice(0,-scale)+'.'+digits.slice(-scale);
}
function compare(rows){
  const groups=new Map();
  for(const r of rows){
    if(String(r.extraction_method||'').startsWith('INTL_')||(r.acquisition==='MANUAL_IMPORT'&&r.source_url_status==='UNCONFIRMED')||r.series_basis!=='EXPLICIT_CONTEXT'||!r.variant_id||r.source_integrity!=='SHA256_OK'||r.evidence_status!=='EVIDENCE_MATCH'||r.extraction_method==='OCR_GRID'||r.role==='INCLUDED_COMPONENT'||r.rate_kind!=='NUMERIC'||!validDate(r.effective_from)||!validDate(r.document_start)||!decimal(r.rate)||String(r.catalog_issue||'').includes('SCOPE_OR_DATE_CONFLICT'))continue;
    if(!groups.has(r.variant_id))groups.set(r.variant_id,[]);
    groups.get(r.variant_id).push(r);
  }
  const out=[];
  for(const group of groups.values()){
    const sorted=group.sort((a,b)=>a.effective_from.localeCompare(b.effective_from));
    // Ambiguous same-date documents are not a comparable sequence.
    if(sorted.length<2||new Set(sorted.map(r=>r.sha256)).size!==sorted.length||new Set(sorted.map(r=>r.effective_from)).size!==sorted.length)continue;
    for(let i=1;i<sorted.length;i++){
      const a=sorted[i-1],b=sorted[i],x=decimal(a.rate),y=decimal(b.rate);
      out.push({airport:b.airport,service:b.service_code,label:b.label,route:b.route_scope,consumer:b.consumer_scope,
        from:a.effective_from,to:b.effective_from,old:a.rate,next:b.rate,delta:exactDelta(x,y),currency:b.currency,vat:b.vat,
        old_document:a.document_number_hint,new_document:b.document_number_hint,old_url:a.url,new_url:b.url,old_sha:a.sha256,new_sha:b.sha256});
    }
  }
  return out;
}
return {SERVICES,ROUTES,CONSUMERS,plan,quote,compare,validDate,routesForAirport};
});
