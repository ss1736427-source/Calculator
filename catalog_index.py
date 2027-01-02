"""Re-index collected tariff rows without re-downloading or repeating OCR.

Metadata are evidence-based hints, never verification or proof of applicability.
"""
import argparse
import csv
import hashlib
import json
import re
import unicodedata
from datetime import date
from pathlib import Path
from archive_index import build_index
from row_evidence import read_manifest, row_status, row_hash
from rate_verification import FIELDS as RATE_FIELDS, configuration as rate_configuration, verify_document, result as rate_result

UNKNOWN = 'UNKNOWN'
EXTRA = ['catalog_id','source_integrity','evidence_status','issuer_hint','document_family_hint','document_number_hint',
         'document_start','document_end','document_consumer','document_route','consumer_scope',
         'route_scope','terminal_hint','service_code','unit_code','effective_from','effective_to',
         'revision_series','series_basis','variant_id','catalog_issue','effective_from_basis','effective_to_basis','observation_state','acquisition','source_url_status','price_conflict','customer_category','section_start','section_page','row_evidence_status','reading_method','reread_fields','note_page','label_status']

def text(s):
    s=str(s or '')
    # Collector escapes leading spreadsheet control characters.
    if len(s)>1 and s[0]=="'" and s[1] in '=+-@':s=s[1:]
    return ' '.join(unicodedata.normalize('NFKC',s).casefold().replace('ё','е').split())

def identifier(*parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()[:32]

def iso(s):
    try:
        return date.fromisoformat(str(s)).isoformat() if re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(s)) else UNKNOWN
    except ValueError:return UNKNOWN

def russian_date(s):
    from tariff_parser import valid_date,doc_date
    d=valid_date(s)
    return d if d!=UNKNOWN else doc_date('вводится с '+s)

DATE=r'(?:\d{2}\.\d{2}\.\d{4}|\d{1,2}\s+[а-я]+\s+\d{4})'

def scope(s):
    x=text(s)
    # Document headings and row labels only. Do not infer scope from VAT/legal notes.
    patterns=[('NON_OPERATOR',r'для\s+физических\s+лиц|для\s+сторонних\s+контрагентов'),
              ('RUSSIAN_OPERATOR',r'российск(?:их|ие)\s+(?:эксплуатант(?:ов|ы)|перевозчик(?:ов|и)|потребител(?:ей|и)|пользовател(?:ей|и))'),
              ('FOREIGN_OPERATOR',r'иностранн(?:ых|ые)\s+(?:эксплуатант(?:ов|ы)|перевозчик(?:ов|и)|потребител(?:ей|и)|пользовател(?:ей|и))')]
    found={k for k,p in patterns if re.search(p,x)}
    return next(iter(found)) if len(found)==1 else UNKNOWN

def row_route(s):
    x=text(s)
    domestic=bool(re.search(r'внутренн\w*\s+(?:воздушн\w*\s+)?(?:лини\w*|перевоз\w*|рейс\w*)|\bdomestic flights\b',x))
    international=bool(re.search(r'международн\w*\s+(?:воздушн\w*\s+)?(?:лини\w*|перевоз\w*|рейс\w*)|\binternational flights\b',x))
    return 'DOMESTIC' if domestic and not international else 'INTERNATIONAL' if international and not domestic else UNKNOWN

def metadata(first, fallback):
    x=text(first)
    issuer=UNKNOWN
    # Match the organization actually named in these first-page headings.
    issuers=[
        ('LED_NCG',r'ооо\s*[«"„]?\s*воздушные ворота северной столицы'),
        ('SVO_MASH',r'ао\s*[«"„]?\s*маш[»"]'),
        ('VVO_TERMINAL',r'ао\s*[«"„]?\s*терминал владивосток'),
        ('VVO_AIRPORT',r'ао\s*[«"„]?\s*международный аэропорт владивосток')]
    ids={k for k,p in issuers if re.search(p,x)}
    if len(ids)==1:issuer=next(iter(ids))
    family=UNKNOWN
    if re.search(r'(?:ставки|прейскурант)\s+аэропортовых сборов и тариф(?:ы|ов) за наземное обслуживание',x):
        family='AIRPORT_AND_HANDLING'
    elif re.search(r'прейскурант\s*(?:№|no)\s*[\d /]+\s*аэропортовых сборов',x):
        family='AIRPORT_CHARGES'
    elif re.search(r'регулируемая ставка аэропортовых сборов за обеспечение транспортной безопасности',x):
        family='SECURITY_CHARGES'
    elif issuer=='LED_NCG' and 'iata 2013' in x:
        family='GROUND_HANDLING'
    elif re.search(r'прейскурант на оказание услуг по изготовлению пропусков',x):
        family='PASSES'
    # Look specifically at the application sentence, not mentions of routes in notes.
    m=re.search(r'ставки аэропортовых сборов и тарифы применяются на\s+([^/]{1,250})',x)
    route=UNKNOWN
    if m:
        phrase=m.group(1)
        if 'внутренних линиях' in phrase and re.search(r'санкт[- ]петербург\s*[-–—]\s*москва',phrase):
            route='DOMESTIC_EXCEPT_MOSCOW' if 'за исключением' in phrase else 'DOMESTIC_MOSCOW' if 'по направлению' in phrase else UNKNOWN
        elif 'международных линиях' in phrase:route='INTERNATIONAL'
        elif 'внутренних линиях' in phrase:route='DOMESTIC'
    # Scope is taken from a title/heading; notes can mention other customers.
    if issuer in ('LED_NCG','SVO_MASH','VVO_AIRPORT','VVO_TERMINAL'):
        consumers=scope(x)
    else:
        consumers=scope(x) if family=='PASSES' else UNKNOWN
    if consumers==UNKNOWN:consumers=fallback.get('document_scope_hint') or UNKNOWN
    start=iso(fallback.get('document_effective_hint'))
    if start==UNKNOWN:
        from tariff_parser import doc_date
        start=doc_date(first)
    if start==UNKNOWN:
        # The VVO header explicitly states the document start; do not use order issue date.
        m=re.search(r'действующих в ао\s*[«"].{2,90}?[»"]\s+с\s+('+DATE+r')\s*(?:г\.)?\s+для',x)
        if m:start=russian_date(m.group(1))
    if start==UNKNOWN:
        # A named price-list title explicitly gives a start for its recipients.
        # Limit the title to before table headings; do not treat approval/order dates as effective.
        heading=re.split(r'\b(?:наименование услуг|цена в руб|единица измерения|№\s*п/п)\b',x,maxsplit=1)[0]
        m=re.search(r'прейскурант на услуги\s+.{1,180}?\s+для\s+.{1,100}?\s+с\s+('+DATE+r')',heading)
        if m:start=russian_date(m.group(1))
    # A blank "term of validity" means unknown. Only an explicit end date is accepted.
    end=UNKNOWN
    m=re.search(r'(?:период действия(?:/term of validity)?\s*[:\s]*(?:до|по)\s+|действует (?:до|по)\s+)('+DATE+r')',x)
    if m:end=russian_date(m.group(1))
    m=re.search(r'(?:номер/number|номер)\s+(\d{3,5}-\d{4})|прейскурант\s*(?:№|no)\s*(\d+\s*/\s*\d+)\s*аэропортовых сборов',x)
    number=next((v.replace(' ','') for v in m.groups() if v),UNKNOWN) if m else UNKNOWN
    return dict(issuer_hint=issuer,document_family_hint=family,document_number_hint=number,
                document_start=start,document_end=end,document_consumer=consumers,document_route=route)

def pass_sections(path):
    """Extract explicit sub-price-list recipients for the passes document.
    PDF coordinates establish which heading governs a table, including page breaks.
    Independent price tables may restart numbering and use the same service name.
    """
    import pymupdf
    from tariff_parser import doc_date
    markers=[]
    categories={'для сторонних контрагентов':'THIRD_PARTY','для государственных учреждений':'GOVERNMENT'}
    try:
        with pymupdf.open(path) as doc:
            for page_no,page in enumerate(doc,1):
                blocks=page.get_text('blocks')
                for phrase,kind in categories.items():
                    for rect in page.search_for(phrase):
                        # Require the preceding heading, not a mention in a footnote.
                        headings=[]
                        for b in blocks:
                            t=text(b[4]);same_block=b[1]<=rect.y0<=b[3] and phrase in t
                            preceding=b[3]<=rect.y0+3 and 0<=rect.y0-b[3]<=85
                            if not (same_block or preceding):continue
                            title=t.split(phrase,1)[0] if same_block else t
                            if re.search(r'прейскурант\s+на оказание услуг по изготовлению пропусков',title):
                                headings.append((b[1],title))
                        if not headings:continue
                        title=max(headings,key=lambda b:b[0])[1]
                        markers.append((page_no,rect.y1,kind,doc_date(title)))
    except (OSError,ValueError,RuntimeError):return []
    return sorted(markers)

def section_for(row, markers):
    try:
        page=int(row.get('page')); y=float(json.loads(row.get('table_bbox','[]'))[1])
    except (ValueError,TypeError,IndexError):return {}
    prior=[m for m in markers if (m[0],m[1])<=(page,y)]
    if not prior:return {}
    p,_,kind,start=prior[-1]
    return {'customer_category':kind,'section_start':start,'section_page':str(p)}

def enrich_row(row,meta,integrity,evidence_status='EVIDENCE_MATCH'):
    r=dict(row);r.update(meta);r['source_integrity']=integrity;r['evidence_status']=evidence_status
    label=text(r.get('label')); context=text(r.get('context')); unit=text(r.get('unit'))
    row_text=label+' '+context+' '+text(r.get('conditions'))
    doc_consumer=meta['document_consumer']; rc=scope(label+' '+text(r.get('conditions')))
    consumer=rc if rc!=UNKNOWN else doc_consumer
    rr=row_route(row_text); dr=meta['document_route']
    conflict=(rc!=UNKNOWN and doc_consumer!=UNKNOWN and rc!=doc_consumer)
    if dr in ('DOMESTIC_MOSCOW','DOMESTIC_EXCEPT_MOSCOW','DOMESTIC') and rr=='INTERNATIONAL':conflict=True
    if dr=='INTERNATIONAL' and rr=='DOMESTIC':conflict=True
    route=dr if dr!=UNKNOWN else rr
    # Only a single literal terminal designation. Do not use terminals mentioned in notes.
    m=re.fullmatch(r'терминал\s+([a-zа-я0-9])',label)
    terminal=m.group(1).upper().translate(str.maketrans({'А':'A','В':'B','С':'C','Е':'E','К':'K','М':'M','Н':'H','О':'O','Р':'P','Т':'T','Х':'X'})) if m else UNKNOWN
    service=r.get('service_code_hint') or UNKNOWN
    u=r.get('unit_code_hint') or UNKNOWN
    # Prefer the named principal charge over services mentioned as being included.
    # Otherwise landing charges with included parking look like two service codes.
    principal=[
        ('LANDING',r'^сбор за взлет[-– ]+посад'),
        ('SECURITY',r'^(?:сбор за )?обеспечение (?:авиационной|транспортной) безопасности'),
        ('PARKING',r'^сбор за (?:сверхнормативную )?стоянку'),
        ('TERMINAL',r'^сбор за предоставление аэровокзала'),
        ('PASSENGER_HANDLING',r'^тариф за обслуживание пассажиров')]
    direct=next((k for k,p in principal if re.search(p,label)),None)
    if direct:service=direct
    if r.get('rate_kind')=='PERCENT' and service=='PARKING':u='PERCENT'
    # Do not treat inspector/person-hour, car-hour or admission pass as aircraft charges.
    if re.search(r'человеко?\s*[-– ]?час|person.hour|машино?\s*[-– ]?час|car.hour',unit) or re.search(r'предоставление персонала|постоянный .*пропуск|разовый .*пропуск|сопровождение автотранспорта|аренда|вип.зал|кабинет|конференц',label):
        service=UNKNOWN;u=UNKNOWN
    if u==UNKNOWN and re.fullmatch(r'(?:руб\.?\s*/\s*)?т(?:онна)?\s+мвм(?:\s+вс)?',unit):u='MTOW_TONNE'
    # More restrictive service/unit combinations; a passenger handling bus is not a per-pax charge.
    supported={'LANDING':{'MTOW_TONNE','AIRCRAFT'},'SECURITY':{'MTOW_TONNE','PASSENGER','AIRCRAFT'},
               'TERMINAL':{'PASSENGER'},'PASSENGER_HANDLING':{'PASSENGER'},'PARKING':{'HOUR','PERCENT'}}
    if service not in supported or u not in supported[service]:service=UNKNOWN
    row_start=iso(r.get('effective_date'));doc_start=iso(r.get('section_start')) if iso(r.get('section_start'))!=UNKNOWN else meta['document_start']
    start=max((d for d in (row_start,doc_start) if d!=UNKNOWN),default=UNKNOWN)
    end=meta['document_end']
    if end!=UNKNOWN and start!=UNKNOWN and end<start:conflict=True
    if all(meta[k]!=UNKNOWN for k in ('issuer_hint','document_family_hint','document_consumer','document_route')):
        series=identifier('EXPLICIT',r.get('airport'),meta['issuer_hint'],meta['document_family_hint'],doc_consumer,dr)
        basis='EXPLICIT_CONTEXT'
    elif all(meta[k]!=UNKNOWN for k in ('issuer_hint','document_family_hint','document_consumer')) and r.get('url'):
        series=identifier('URL',r.get('airport'),meta['issuer_hint'],meta['document_family_hint'],doc_consumer,dr,r['url'])
        basis='SAME_URL_ONLY'
    else:
        series=identifier('DOCUMENT',r.get('airport'),r.get('sha256'))
        basis='DOCUMENT_ONLY'
    variant=identifier(series,r.get('customer_category') or UNKNOWN,r.get('item'),label,context,unit,text(r.get('row_note')),text(r.get('conditions')),r.get('currency'),r.get('vat'),consumer,route,terminal)
    rid=identifier(r.get('airport'),r.get('sha256'),r.get('page'),r.get('table_bbox'),r.get('row'),r.get('item'))
    issues=[]
    if conflict:issues.append('SCOPE_OR_DATE_CONFLICT')
    if integrity!='SHA256_OK':issues.append('SOURCE_NOT_VERIFIED')
    if evidence_status!='EVIDENCE_MATCH':issues.append('EVIDENCE_UNAVAILABLE')
    if start==UNKNOWN:issues.append('START_UNKNOWN')
    if consumer==UNKNOWN:issues.append('CONSUMER_UNKNOWN')
    if route==UNKNOWN:issues.append('ROUTE_UNKNOWN')
    if end==UNKNOWN:issues.append('END_UNKNOWN')
    if basis=='DOCUMENT_ONLY':issues.append('SERIES_UNCONFIRMED')
    r.update(catalog_id=rid,consumer_scope=consumer,route_scope=route,terminal_hint=terminal,service_code=service,unit_code=u,
             effective_from=start,effective_to=end,effective_from_basis='ROW_EXPLICIT' if row_start==start and start!=UNKNOWN else 'SECTION_EXPLICIT' if iso(r.get('section_start'))==start and start!=UNKNOWN else 'DOCUMENT_EXPLICIT' if start!=UNKNOWN else 'NOT_EXTRACTED',effective_to_basis='DOCUMENT_EXPLICIT' if end!=UNKNOWN else 'NOT_STATED',revision_series=series,series_basis=basis,variant_id=variant,
             catalog_issue='|'.join(issues))
    return r

def coverage_changes(index, rows):
    """Compare services, not prices, with the last readable edition at each URL."""
    from collections import Counter, defaultdict
    editions=defaultdict(list)
    for entry in index['versions']:
        if entry['acquisition']=='ONLINE' and entry['integrity']=='SHA256_OK':
            editions[entry['airport'],entry['url']].append(entry)
    found=defaultdict(Counter)
    labels={}
    for row in rows:
        if row.get('row_evidence_status')!='ROW_MATCH':
            continue
        airport=row['airport']
        identity=tuple(text(row.get(f)) for f in ('label','unit','currency','vat'))
        if airport in ('TRN','TIU'):
            identity+=(text(row.get('context')),)
        found[airport,row['sha256']][identity]+=1
        labels[identity]=row['label'][:140]
    changes=[]
    for (airport,url),versions in editions.items():
        versions.sort(key=lambda e:e['version'])
        last=versions[-1]
        if not last['latest_for_url']:
            continue
        now=found[airport,last['sha256']]
        for previous in reversed(versions[:-1]):
            before=found[airport,previous['sha256']]
            if previous['sha256']==last['sha256'] or not before:
                continue
            lost=before-now
            if lost:
                changes.append(dict(airport=airport,url=url,sha256=last['sha256'],
                                    reference=previous['sha256'],before=sum(before.values()),
                                    now=sum(now.values()),missing=sum(lost.values()),
                                    examples=list(dict.fromkeys(labels[k] for k in lost))[:3]))
            break
    return changes


def reindex(root, sources=None):
    root=Path(root)
    rows=[]; fields=[]; seen={}; duplicate_conflicts=set()
    for name,historical in [('candidates.csv',False),('archive_candidates.csv',True)]:
        path=root/name
        if not path.is_file():continue
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f,delimiter=';')
            fields=list(dict.fromkeys(fields+list(reader.fieldnames or [])))
            for r in reader:
                r['archive_only']='True' if historical else 'False'
                fingerprint=(r.get('airport'),r.get('sha256'),r.get('page'),r.get('table_bbox'),r.get('row'),r.get('item'))
                if fingerprint in seen:
                    prior=seen[fingerprint]
                    if prior['archive_only']==r['archive_only'] and row_hash(prior)!=row_hash(r):
                        duplicate_conflicts.add(fingerprint)
                    continue
                seen[fingerprint]=r;rows.append(r)
    if not fields:raise FileNotFoundError('candidates.csv or archive_candidates.csv missing')
    airports=sorted({r['airport'] for r in rows if re.fullmatch(r'[A-Z0-9]{3,4}',r.get('airport',''))})
    if sources is None:
        sources=json.loads((Path(__file__).resolve().parent/'sources.json').read_text(encoding='utf-8'))
    sources=[*sources,*({'id':a} for a in airports if a not in {s['id'] for s in sources})]
    index=build_index(sources,root)
    tmp=root/'archive_index.json.tmp';tmp.write_text(json.dumps(index,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(root/'archive_index.json')
    latest={(v['airport'],v['sha256']) for v in index['versions'] if v['latest_for_url']}
    observed={(v['airport'],v['sha256']) for v in index['versions']}
    outside_scope={(v['airport'],v['sha256']) for v in index['versions'] if v.get('document_scope_review')}
    integrity={(v['airport'],v['sha256']):v['integrity'] for v in index['versions']}
    online={(v['airport'],v['sha256']) for v in index['versions'] if v.get('acquisition')=='ONLINE'}
    manual={(v['airport'],v['sha256']) for v in index['versions'] if v.get('acquisition')=='MANUAL_IMPORT'}
    provenance={}
    priority={'ONLINE':0,'DECLARED':1,'UNCONFIRMED':2}
    for v in index['versions']:
        key=(v['airport'],v['sha256'])
        if key not in provenance or priority[v['source_url_status']]<priority[provenance[key]['source_url_status']]:
            provenance[key]=v
    cache={};out=[];excluded_scope_rows=0
    audits={};rate_checks={}
    from collections import defaultdict
    scans=defaultdict(list)
    for row in rows:
        if row.get('extraction_method')=='OCR_GRID':
            scans[row.get('airport'),row.get('sha256')].append(row)
    rate_config=rate_configuration() if scans else None
    for r in rows:
        key=(r.get('airport'),r.get('sha256'))
        if key in outside_scope:
            # Keep raw candidates.csv intact; only exclude these rows from the flight-tariff catalog.
            excluded_scope_rows+=1
            continue
        if key not in cache:
            first='';evidence_status='EVIDENCE_UNAVAILABLE';manifest_state='UNAVAILABLE';hashes=set()
            if key[0] in airports and re.fullmatch(r'[a-f0-9]{64}',key[1] or '') and integrity.get(key)=='SHA256_OK':
                p=root/key[0]/(key[1]+'.evidence.json')
                try:
                    d=json.loads(p.read_text(encoding='utf-8'))
                    if d.get('sha256')==key[1] and isinstance(d.get('pages'),list) and d['pages'] and isinstance(d['pages'][0],dict):
                        first=str(d['pages'][0].get('text') or '');evidence_status='EVIDENCE_MATCH'
                        manifest_state,hashes=read_manifest(d)
                        if manifest_state=='BOUND':
                            if key in scans:
                                rate_checks[key]=verify_document(p.parent,key[1],d,scans[key],hashes,rate_config)
                            for page in d['pages']:
                                if not isinstance(page,dict):continue
                                point=(key,str(page.get('page',page.get('table'))))
                                audit=page.get('adaptive_read',{})
                                corrections={}
                                for c in audit.get('corrections',[]):
                                    corrections.setdefault(str(c['row']),[]).append(str(c['column']))
                                notes={str(m['row']):m for m in audit.get('markers',[]) if 'note_page' in m}
                                labels={str(m['row']):m['status'] for m in audit.get('labels',[])}
                                audits[point]=(page.get('reading',{}).get('method',''),corrections,notes,labels)
                except (OSError,ValueError,TypeError,AttributeError,IndexError):pass
            sections=pass_sections(root/key[0]/(key[1]+'.pdf')) if evidence_status=='EVIDENCE_MATCH' and metadata(first,{})['document_family_hint']=='PASSES' else []
            cache[key]=(first,evidence_status,sections,manifest_state,hashes,{})
        first,evidence_status,sections,manifest_state,hashes,metadata_cache=cache[key]
        # Document hints are extraction fields: a changed first CSV row must not
        # poison the date or recipient of every other row from this original.
        hints=(r.get('document_effective_hint'),r.get('document_scope_hint'))
        if hints not in metadata_cache:metadata_cache[hints]=metadata(first,r)
        meta=metadata_cache[hints]
        # Verify the original CSV fields before enrichment mutates the row.
        r['row_evidence_status']=row_status(r,manifest_state,hashes)
        if (r.get('airport'),r.get('sha256'),r.get('page'),r.get('table_bbox'),r.get('row'),r.get('item')) in duplicate_conflicts:
            r['row_evidence_status']='DUPLICATE_ROW_CONFLICT'
        if r['row_evidence_status'] in ('ROW_MISMATCH','EVIDENCE_CORRUPT','DUPLICATE_ROW_CONFLICT'):
            evidence_status='EVIDENCE_ROW_MISMATCH'
        if sections:r.update(section_for(r,sections))
        if key in observed and key not in latest:r['archive_only']='True'
        r['acquisition']='ONLINE' if key in online else 'MANUAL_IMPORT' if key in manual else 'UNTRACKED'
        origin=provenance.get(key,{})
        r['source_url_status']=origin.get('source_url_status','UNCONFIRMED')
        r['url']=origin.get('final_url') or origin.get('url') or ''
        r['observation_state']='LATEST_OBSERVED' if key in latest else 'OLDER_OBSERVATION' if key in observed else 'UNTRACKED'
        item=enrich_row(r,meta,integrity.get(key,'UNVERIFIED'),evidence_status)
        if r.get('extraction_method')=='OCR_GRID':
            proof=rate_checks.get(key,{}).get(row_hash(r)) if r['row_evidence_status']=='ROW_MATCH' else None
            item.update(proof or rate_result())
        else:
            item.update({f:'' for f in RATE_FIELDS})
        if r['row_evidence_status']=='ROW_MATCH':
            method,corrections,notes,labels=audits.get((key,str(r['page'])),('',{},{},{}))
            if r.get('extraction_method')=='OCR_GRID':
                item['label_status']=labels.get(str(r['row']),'UNCHECKED')
            fields_read=corrections.get(str(r['row']),[])
            item.update(reading_method=method or ('OCR_RETRY' if fields_read else ''),
                        reread_fields=','.join(fields_read))
            note=notes.get(str(r['row']))
            if (note and note['text'] in item.get('conditions','') and
                    UNKNOWN not in (iso(note['start']),iso(note['end']))):
                starts=[v for v in (item['effective_from'],note['start']) if v!=UNKNOWN]
                ends=[v for v in (item['effective_to'],note['end']) if v!=UNKNOWN]
                if max(starts)>min(ends):
                    item['catalog_issue']+='|SCOPE_OR_DATE_CONFLICT'
                else:
                    if note['start']==max(starts):item['effective_from_basis']='FOOTNOTE'
                    if note['end']==min(ends):item['effective_to_basis']='FOOTNOTE'
                    item.update(effective_from=max(starts),effective_to=min(ends),note_page=note['note_page'],
                                catalog_issue='|'.join(t for t in item['catalog_issue'].split('|')
                                                       if t not in ('END_UNKNOWN','START_UNKNOWN')))
        out.append(item)
    # Same strict variant and effective start, differing amounts: never select automatically.
    groups={}
    for r in out:
        if r['archive_only']=='True' or r['effective_from']==UNKNOWN or r.get('rate_kind')!='NUMERIC':continue
        groups.setdefault((r['variant_id'],r['effective_from']),[]).append(r)
    from decimal import Decimal, InvalidOperation
    for group in groups.values():
        try: conflict=len({Decimal(r['rate']) for r in group})>1
        except (InvalidOperation,KeyError):conflict=False
        if conflict:
            for r in group:r['price_conflict']='True'
    fields=list(dict.fromkeys(fields+['archive_only']+EXTRA+list(RATE_FIELDS)))
    temp=root/'catalog.csv.tmp'
    with temp.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields,delimiter=';',extrasaction='ignore')
        writer.writeheader()
        for row in out:writer.writerow({k:("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v) for k,v in row.items()})
    temp.replace(root/'catalog.csv')
    from collections import Counter
    result={'version':'0.9-dev8','rows':len(out),'excluded_scope_rows':excluded_scope_rows,'configured_airports':[s['id'] for s in sources],'airport_rows':dict(Counter(r['airport'] for r in out if r['archive_only']!='True')),'missing_start':sum(r['effective_from']==UNKNOWN for r in out),'price_conflicts':sum(r.get('price_conflict')=='True' for r in out),'archive_only':sum(r['archive_only']=='True' for r in out),
            'rate_verification':dict(Counter(r['rate_check'] for r in out if r.get('rate_check'))),
            'reading_methods':dict(Counter(r['reading_method'] for r in out if r.get('reading_method'))),
            'bounded_by_note':sum(bool(r.get('note_page')) for r in out),
            'source_integrity':dict(Counter(r['source_integrity'] for r in out)),
            'evidence_status':dict(Counter(r['evidence_status'] for r in out)),
            'row_evidence_status':dict(Counter(r['row_evidence_status'] for r in out)),
            'series_basis':dict(Counter(r['series_basis'] for r in out)),
            'consumer_scope':dict(Counter(r['consumer_scope'] for r in out)),
            'route_scope':dict(Counter(r['route_scope'] for r in out)),
            'publication':'BLOCKED'}
    result['coverage_changes']=coverage_changes(index,out)
    tmp=root/'catalog_report.json.tmp';tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(root/'catalog_report.json')
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=Path(__file__).resolve().parent/'output')
    p.add_argument('--sources',type=Path)
    args=p.parse_args()
    configured=json.loads(args.sources.read_text(encoding='utf-8')) if args.sources else None
    from collector_service import worker_lock
    with worker_lock(args.output) as acquired:
        if not acquired:raise SystemExit('Background collector active; use collector_service.py --request reindex')
        print(json.dumps(reindex(args.output,configured),ensure_ascii=False,indent=2))

