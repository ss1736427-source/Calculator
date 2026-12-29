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

UNKNOWN = 'UNKNOWN'
EXTRA = ['catalog_id','source_integrity','evidence_status','issuer_hint','document_family_hint','document_number_hint',
         'document_start','document_end','document_consumer','document_route','consumer_scope',
         'route_scope','terminal_hint','service_code','unit_code','effective_from','effective_to',
         'revision_series','series_basis','variant_id','catalog_issue']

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
        # The VVO header explicitly states the document start; do not use order issue date.
        m=re.search(r'действующих в ао\s*[«"].{2,90}?[»"]\s+с\s+('+DATE+r')\s*(?:г\.)?\s+для',x)
        if m:start=russian_date(m.group(1))
    # A blank "term of validity" means unknown. Only an explicit end date is accepted.
    end=UNKNOWN
    m=re.search(r'(?:период действия(?:/term of validity)?\s*[:\s]*(?:до|по)\s+|действует (?:до|по)\s+)('+DATE+r')',x)
    if m:end=russian_date(m.group(1))
    m=re.search(r'(?:номер/number|номер)\s+(\d{3,5}-\d{4})|прейскурант\s*(?:№|no)\s*(\d+\s*/\s*\d+)\s*аэропортовых сборов',x)
    number=next((v.replace(' ','') for v in m.groups() if v),UNKNOWN) if m else UNKNOWN
    return dict(issuer_hint=issuer,document_family_hint=family,document_number_hint=number,
                document_start=start,document_end=end,document_consumer=consumers,document_route=route)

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
    row_start=iso(r.get('effective_date'));doc_start=meta['document_start']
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
    variant=identifier(series,r.get('item'),label,context,unit,text(r.get('row_note')),text(r.get('conditions')),r.get('currency'),r.get('vat'),consumer,route,terminal)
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
             effective_from=start,effective_to=end,revision_series=series,series_basis=basis,variant_id=variant,
             catalog_issue='|'.join(issues))
    return r

def reindex(root):
    root=Path(root)
    rows=[]; fields=[]; seen=set()
    for name,historical in [('candidates.csv',False),('archive_candidates.csv',True)]:
        path=root/name
        if not path.is_file():continue
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f,delimiter=';')
            fields=list(dict.fromkeys(fields+list(reader.fieldnames or [])))
            for r in reader:
                r['archive_only']='True' if historical else 'False'
                fingerprint=(r.get('airport'),r.get('sha256'),r.get('page'),r.get('table_bbox'),r.get('row'),r.get('item'))
                if fingerprint in seen:continue
                seen.add(fingerprint);rows.append(r)
    if not fields:raise FileNotFoundError('candidates.csv or archive_candidates.csv missing')
    airports=sorted({r['airport'] for r in rows if re.fullmatch(r'[A-Z0-9]{3,4}',r.get('airport',''))})
    index=build_index([{'id':a} for a in airports],root)
    integrity={(v['airport'],v['sha256']):v['integrity'] for v in index['versions']}
    cache={};out=[]
    for r in rows:
        key=(r.get('airport'),r.get('sha256'))
        if key not in cache:
            first='';evidence_status='EVIDENCE_UNAVAILABLE'
            if key[0] in airports and re.fullmatch(r'[a-f0-9]{64}',key[1] or '') and integrity.get(key)=='SHA256_OK':
                p=root/key[0]/(key[1]+'.evidence.json')
                try:
                    d=json.loads(p.read_text(encoding='utf-8'))
                    if d.get('sha256')==key[1] and d.get('pages'):
                        first=d['pages'][0].get('text','');evidence_status='EVIDENCE_MATCH'
                except (OSError,ValueError,TypeError):pass
            cache[key]=(metadata(first,r),evidence_status)
        meta,evidence_status=cache[key]
        out.append(enrich_row(r,meta,integrity.get(key,'UNVERIFIED'),evidence_status))
    fields=list(dict.fromkeys(fields+['archive_only']+EXTRA))
    temp=root/'catalog.csv.tmp'
    with temp.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields,delimiter=';',extrasaction='ignore')
        writer.writeheader()
        for row in out:writer.writerow({k:("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v) for k,v in row.items()})
    temp.replace(root/'catalog.csv')
    from collections import Counter
    result={'version':'0.8-dev1','rows':len(out),'archive_only':sum(r['archive_only']=='True' for r in out),
            'source_integrity':dict(Counter(r['source_integrity'] for r in out)),
            'evidence_status':dict(Counter(r['evidence_status'] for r in out)),
            'series_basis':dict(Counter(r['series_basis'] for r in out)),
            'consumer_scope':dict(Counter(r['consumer_scope'] for r in out)),
            'route_scope':dict(Counter(r['route_scope'] for r in out)),
            'publication':'BLOCKED'}
    tmp=root/'catalog_report.json.tmp';tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(root/'catalog_report.json')
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=Path(__file__).resolve().parent/'output')
    print(json.dumps(reindex(p.parse_args().output),ensure_ascii=False,indent=2))
