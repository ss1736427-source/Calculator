"""Conservative, provenance-bearing PDF table extraction. Never authorizes a tariff."""
import re, datetime as dt
from decimal import Decimal, InvalidOperation
import pymupdf

def clean(s): return ' '.join((s or '').split())
def decimal(s):
    s=clean(s)
    if ' ' in s and not re.fullmatch(r'[0-9]{1,3}(?: [0-9]{3})+(?:[.,][0-9]+)?',s):
        return None
    s=s.replace(' ','').replace(',','.')
    if not re.fullmatch(r'\d+(?:\.\d+)?',s): return None
    try: return str(Decimal(s))
    except InvalidOperation: return None
def valid_date(s):
    m=re.search(r'(?<!\d)\d{1,2}\.\d{1,2}\.\d{4}(?!\d)',s or '')
    if not m: return 'UNKNOWN'
    try: return dt.datetime.strptime(m.group(),'%d.%m.%Y').date().isoformat()
    except ValueError: return 'UNKNOWN'
def doc_date(text):
    # Only explicit date of introduction or effective start, not arbitrary dates.
    m=re.search(r'(?:дата\s+ввода(?:\s*/\s*date\s+of\s+introduction)?|действующ\w*\s+с|ввод(?:ится|ятся)\s+с|вступа(?:ет|ют)\s+в\s+силу\s+с|действу(?:ет|ют)\s+с|effective\s+from)\s*[:\s]*(\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}\s+[а-яё]+\s+\d{4})',text,re.I)
    if not m: return 'UNKNOWN'
    date=valid_date(m.group(1))
    if date!='UNKNOWN': return date
    months='января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
    try:
        day,month,year=m.group(1).lower().split()
        return dt.date(int(year),months.index(month)+1,int(day)).isoformat()
    except (ValueError,TypeError):return 'UNKNOWN'
def document_scope(text):
    # A title may distinguish operator charges from non-operator services.
    x=clean(text).lower()
    if re.search(r'для\s+физических\s+лиц',x):
        return 'NON_OPERATOR'
    if re.search(r'для\s+российских\s+эксплуатантов|для\s+российских\s+перевозчиков',x):
        return 'RUSSIAN_OPERATOR'
    if re.search(r'для\s+иностранных\s+эксплуатантов|для\s+иностранных\s+перевозчиков',x):
        return 'FOREIGN_OPERATOR'
    return 'UNKNOWN'
def currency(s):
    x=s.lower()
    if re.search(r'\brub\b|руб',x): return 'RUB'
    if re.search(r'\busd\b|доллар',x): return 'USD'
    if re.search(r'\beur\b|евро',x): return 'EUR'
    return 'UNKNOWN'
def header(r):
    low=[clean(x).lower() for x in r]
    def find(pred):return next((i for i,x in enumerate(low) if pred(x)),None)
    name=find(lambda x:'наименование' in x)
    unit=find(lambda x:'единиц' in x or bool(re.search(r'ед\.?\s*измерен',x)))
    rate=find(lambda x:bool(re.search(r'величина|размер|ставка|стоимость|цена|тариф без|тариф с ндс|tariff before tax',x)) and ('ндс' in x or 'сбор' in x or 'стоимость' in x or 'тариф' in x or 'руб' in x))
    if None in (name,unit,rate) or len({name,unit,rate})<3 or name<1 or '№' not in low[0]:return None
    # Multi-cell numbering (e.g. 1 | 2 | 3) or one numeric ID column.
    if any(low[i] for i in range(1,name)):return None
    h=low[rate]
    vat='EXCLUDED' if re.search(r'без\s+(?:уч[её]та\s+)?ндс|without vat|before tax',h) else 'INCLUDED' if re.search(r'с\s+ндс|включая\s+ндс|с\s+уч[её]том\s+ндс|including vat',h) else 'UNKNOWN'
    return dict(n=name,u=unit,v=rate,vat=vat,currency=currency(h),cur=find(lambda x:'валют' in x),date=find(lambda x:'дата ввода' in x or 'дата начала действия' in x or 'effective from' in x),note=find(lambda x:'примечан' in x or 'доп. документ' in x),conditions=find(lambda x:'условия примен' in x),width=len(r))
def item_id(r,h):
    pieces=[x.strip('.') for x in r[:h['n']] if x]
    if not pieces or not all(re.fullmatch(r'\d+(?:\.\d+)*',x) for x in pieces):return None
    return '.'.join(pieces)
def field(r,i):return r[i] if i is not None and i<len(r) else ''
def compatible(rows,h):
    if not rows or any(len(r)!=h['width'] for r in rows):return False
    # A continuation must begin with numbered tariff rows, not an appendix/title.
    for row in rows[:3]:
        r=[clean(x) for x in row]
        if item_id(r,h) and field(r,h['n']):return True
    return False
def row_candidates(rows,h,trail,meta,page,bbox,offset=0):
    out=[]
    for ix,row in enumerate(rows,offset+1):
        r=[clean(x) for x in row]
        if len(r)!=h['width'] or r==[str(i) for i in range(1,len(r)+1)]:continue
        code=item_id(r,h); label=field(r,h['n'])
        if not code or not label or label==r[0]:continue
        ancestors=code.split('.')
        parents=[trail.get('.'.join(ancestors[:i]),'') for i in range(1,len(ancestors))]
        # Remove same/lower-level old descendants when numbers restart.
        for k in list(trail):
            if k==code or k.startswith(code+'.'):del trail[k]
        trail[code]=label
        unit=field(r,h['u']); raw=field(r,h['v'])
        if not unit:continue
        value=decimal(raw)
        kind='NUMERIC' if value is not None else 'FORMULA_OR_TEXT' if raw else 'MISSING'
        cur=currency(field(r,h['cur'])) if h['cur'] is not None else h['currency']
        if cur=='UNKNOWN' and h['cur'] is None:cur=currency(unit)
        if '%' in unit or (raw and re.match(r'\d+(?:[,.]\d+)?\s*%',raw)):
            cur='NOT_APPLICABLE';kind='PERCENT' if value is not None else 'FORMULA_OR_TEXT'
        component=bool(re.search(r'в\s*т\s*\.\s*ч\s*\.|в том числе',label,re.I))
        out.append({**meta,'page':page,'table_bbox':list(bbox),'row':ix,'item':code,'label':label,'context':' / '.join(x for x in parents if x),'unit':unit,'rate':value if value is not None else '', 'rate_raw':raw,'rate_kind':kind,'currency':cur,'vat':h['vat'],'role':'INCLUDED_COMPONENT' if component else 'UNRESOLVED','effective_date':valid_date(field(r,h['date'])) if h['date'] is not None else 'UNKNOWN','row_note':field(r,h['note']),'conditions':field(r,h['conditions']),'status':'REVIEW','calculable':False})
    return out
def extract_rows(rows,meta,page,bbox):
    for i,r in enumerate(rows):
        h=header(r)
        if h:return row_candidates(rows[i+1:],h,{},meta,page,bbox,i+1)
    return []
def geometry(table):
    # table bbox plus median column edges from available full-width cell rows.
    edges=[]
    for _,row in enumerate(table.rows):
        cells=row.cells
        if cells and all(c is not None for c in cells):
            edges=[c[0] for c in cells]+[cells[-1][2]];break
    return list(edges or (table.bbox[0],table.bbox[2]))
def same_geometry(a,b):
    return len(a)==len(b) and max(abs(x-y) for x,y in zip(a,b))<=4
def extract_pdf(path,meta,ocr=False,tessdata=None):
    records=[];issues=[];evidence=[]; active=None; scan_active=None
    with pymupdf.open(path) as doc:
        first=doc[0].get_text() if len(doc) else ''
        hint=doc_date(first)
        meta={**meta,'document_effective_hint':hint,'document_scope_hint':document_scope(first)}
        for ix,p in enumerate(doc,1):
            text=p.get_text(); entry={'page':ix,'text':text,'method':'PDF_TEXT'}
            if not text.strip():
                active=None
                if ocr:
                    try:
                        from ocr_support import locate_tessdata
                        tessdata=locate_tessdata(tessdata)
                        if not tessdata: raise RuntimeError('Install Tesseract Russian and English language data')
                        from scan_table import extract_scan
                        rr, scan_issues, entry, scan_active=extract_scan(p,meta,ix,tessdata,scan_active)
                        if ix==1:
                            meta={**meta,'document_effective_hint':doc_date(entry['text']),
                                  'document_scope_hint':document_scope(entry['text'])}
                            for r in rr:r.update(document_effective_hint=meta['document_effective_hint'],document_scope_hint=meta['document_scope_hint'])
                        records.extend(rr);issues.extend(scan_issues)
                    except Exception as e:
                        scan_active=None;issues.append({'page':ix,'issue':'OCR_FAILED','detail':str(e)})
                else:issues.append({'page':ix,'issue':'OCR_REQUIRED'})
                evidence.append(entry);continue
            scan_active=None
            evidence.append(entry)
            try:
                tables=p.find_tables().tables; extracted=0; recognized=False
                for t in tables:
                    rows=t.extract(); g=geometry(t); found=next(((i,h) for i,r in enumerate(rows) if (h:=header(r))),None)
                    if found:
                        off,h=found; trail={}; recognized=True
                    elif active and active[3]==ix-1 and compatible(rows,active[0]) and same_geometry(g,active[2]):
                        off=-1;h,trail,_,_=active;recognized=True
                    else:
                        from international_tariffs import english_table
                        extra=english_table(rows,{k:v for k,v in meta.items() if k!='document_effective_hint'},ix,issues)
                        if extra:
                            for rec in extra:
                                rec.update(document_effective_hint=meta['document_effective_hint'],table_bbox=list(t.bbox),extraction_method='INTL_PDF')
                            records.extend(extra)
                            recognized=True
                            extracted+=len(extra)
                            active=None
                            continue
                        # A different table layout breaks inheritance; metadata before a first header is harmless.
                        if active and active[3]<ix:active=None
                        continue
                    rr=row_candidates(rows[off+1:],h,trail,meta,ix,t.bbox,off+1)
                    records.extend(rr);extracted+=len(rr);active=(h,trail,g,ix)
                if not recognized:
                    issues.append({'page':ix,'issue':'NO_SUPPORTED_TARIFF_TABLE_OR_APPENDIX'})
                    active=None
                elif not extracted:issues.append({'page':ix,'issue':'NO_TARIFF_ROWS'})
            except Exception as exc:
                active=None;issues.append({'page':ix,'issue':'TABLE_ERROR','detail':str(exc)})
    if any(p.get('adaptive_read',{}).get('markers') for p in evidence):
        from adaptive_scan import attach_periods
        attach_periods(records,evidence)
    if any(p.get('adaptive_read',{}).get('labels') for p in evidence):
        from scan_labels import bind_references
        bind_references(records,evidence)
    return records,issues,evidence
