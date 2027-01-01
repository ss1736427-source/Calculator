"""Review-only English tables and narrowly scoped layouts from airport operators."""
from datetime import date
from decimal import Decimal
import re
from tariff_parser import clean
from adaptive_tables import key, profile_layout, paired_grid, paired_rows

UNKNOWN = 'UNKNOWN'
SYMBOLS = {'€':'EUR', '£':'GBP', 'A$':'AUD', 'NZ$':'NZD', 'US$':'USD'}
MONTHS = 'january february march april may june july august september october november december'.split()


def exact_date(s):
    """Only explicit ISO, dot-separated DMY or named months. Avoid ambiguous slash dates."""
    s = clean(s).lower()
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', s):
            return date.fromisoformat(s).isoformat()
        if re.fullmatch(r'\d{1,2}\.\d{1,2}\.\d{4}', s):
            d, m, y = map(int, s.split('.'))
            return date(y, m, d).isoformat()
        match = re.fullmatch(r'(\d{1,2})(?:st|nd|rd|th)? ([a-z]+) (\d{4})', s)
        if match:
            d, m, y = match.groups()
            return date(int(y), MONTHS.index(m)+1, int(d)).isoformat()
    except ValueError:
        pass
    return UNKNOWN


def price(raw, expected=UNKNOWN):
    """No guessing dollar country, decimal grouping, formulas or amounts in prose."""
    m = re.fullmatch(r'(?:(NZ\$|US\$|A\$|[€£$]|[A-Z]{3})\s*)?([0-9][0-9., ]*?)(?:\s*([A-Z]{3}|[€£]))?', clean(raw))
    if not m:
        return None
    prefix, number, suffix = m.groups()
    if prefix == '$' and expected not in ('AUD', 'NZD', 'USD', 'CAD', 'SGD', 'HKD'):
        return None
    currencies = {SYMBOLS.get(c, c) for c in (prefix, suffix, expected) if c and c not in ('$', UNKNOWN)}
    if len(currencies) != 1:
        return None
    currency = currencies.pop()
    if currency not in {'EUR','GBP','USD','CAD','AUD','NZD','SGD','HKD','CHF','KZT','RUB','AED','ISK','JPY','CNY','NOK','SEK','PLN','INR'}:
        return None
    if re.fullmatch(r'\d{1,3}(?: \d{3})+(?:[.,]\d{1,2})?',number):
        number=number.replace(' ','').replace(',','.')
    elif re.fullmatch(r'\d{1,3}(?:,\d{3})+\.\d{1,4}',number):
        number=number.replace(',','')
    elif re.fullmatch(r'\d{1,3}(?:\.\d{3})+,\d{1,4}',number):
        number=number.replace('.','').replace(',','.')
    elif re.fullmatch(r'\d+(?:[.,](?:\d{1,2}|\d{4}))?',number):
        number=number.replace(',','.')
    else:
        return None
    if len(number)>20 or len(number.split('.')[0])>15:return None
    return str(Decimal(number)), currency


def candidate(meta, loc, label, unit, raw, currency, *, context='', conditions='', tax=UNKNOWN,
              start=UNKNOWN, doc_start=UNKNOWN, note='', method='INTL_TABLE', bbox=()):
    parsed = price(raw, currency)
    if not parsed or not clean(label) or not clean(unit):
        return None
    page, row, item = loc
    return dict(**meta, page=page, table_bbox=list(bbox), row=row, item=str(item),
                label=clean(label), context=clean(context), unit=clean(unit),
                rate=parsed[0], rate_raw=clean(raw), currency=parsed[1], rate_kind='NUMERIC',
                vat=tax, role='UNRESOLVED', effective_date=start, row_note=clean(note),
                conditions=clean(conditions), status='REVIEW', calculable=False,
                extraction_method=method, document_effective_hint=doc_start)


def english_table(table, meta, page, issues):
    """Well-defined flat schemas only. Header names can also be JSON/XML keys."""
    aliases = {'service':'name','service name':'name','description':'name','charge description':'name',
               'name':'name','item':'item','id':'item','number':'item','no.':'item','no':'item',
               'unit':'unit','unit of measure':'unit','basis':'unit','rate':'rate','price':'rate',
               'fee':'rate','amount':'rate','currency':'currency','currency code':'currency',
               'effective from':'start','valid from':'start','effective date':'start',
               'conditions':'conditions','notes':'notes','vat':'vat'}
    aliases.update({
        'charge':'name','service description':'name','charge name':'name','tariff':'rate','unit price':'rate',
        'price per unit':'rate','unit of measurement':'unit','applicable from':'start','tax':'vat',
        'услуга':'name','наименование услуги':'name','наименование':'name','единица измерения':'unit',
        'ед изм':'unit','ставка':'rate','тариф':'rate','валюта':'currency','действует с':'start',
        'дата начала действия':'start','ндс':'vat','условия':'conditions','примечание':'notes',
        'leistung':'name','einheit':'unit','preis':'rate','entgelt':'rate','währung':'currency','gültig ab':'start',
        'prestation':'name','unité':'unit','tarif':'rate','devise':'currency','date d effet':'start',
        'servizio':'name','unità':'unit','tariffa':'rate','valuta':'currency','valido dal':'start'})
    for ix, header in enumerate(table):
        names = [key(s) for s in header]
        keys = [aliases.get(s) for s in names]
        if not {'name','unit','rate'} <= set(keys):
            continue
        if None in keys or len(set(keys)) != len(keys):
            issues.append({'issue':'SCHEMA_REVIEW','page':page})
            return []
        rows = []
        for n, values in enumerate(table[ix+1:],ix+2):
            if not any(values) or list(map(key,values))==names:
                continue
            fields = dict(zip(keys, map(clean,values)))
            start = exact_date(fields.get('start',''))
            tax = {'included':'INCLUDED','excluded':'EXCLUDED','включён':'INCLUDED','без ндс':'EXCLUDED','с ндс':'INCLUDED'}.get(fields.get('vat','').lower(),UNKNOWN)
            r = None
            name = fields.get('name','')
            aviation = re.search(r'\b(aircraft|aerodrome|passengers?|landing|take[- ]?off|airside|runway|apron|MTOW|aviation|взл[её]т\w*|посадк\w*|аэропорт\w*|аэровокзал\w*|пассажир\w*|fluggast\w*|landegebühr\w*|landung|atterrissage|avion|passagers?|atterraggio|aeromobil\w*|passeggeri)\b',name,re.I)
            other = re.search(r'\b(car|cars|taxi|training course|hotel|procurement|закупк\w*|автомобил\w*|гостиниц\w*)\b',name,re.I)
            if (aviation and not other and len(values)==len(keys) and
                    (not fields.get('start') or start!=UNKNOWN)):
                r = candidate(meta,(page,n,fields.get('item') or n),fields['name'],fields['unit'],
                              fields['rate'],fields.get('currency','').upper() or UNKNOWN,
                              start=start,tax=tax,conditions=fields.get('conditions',''),note=fields.get('notes',''))
            if r:
                rows.append(r)
            else:
                issues.append({'issue':'INTL_ROW_REVIEW','page':page,'row':n})
        return rows
    return []


def text(node):
    return clean(' '.join(node.itertext()))


def grid(table):
    """Expand only an explicit first-column rowspan. Never propagate a price."""
    rows = []
    carry = None
    for tr in table.xpath('./tr|./thead/tr|./tbody/tr|./tfoot/tr'):
        cells = tr.xpath('./td|./th')
        parts = []
        if carry:
            label, count = carry
            parts.append(label)
            carry = (label,count-1) if count>1 else None
        for c in cells:
            span = int(c.get('rowspan','1'))
            if span!=1:
                if parts or not 1<span<=100 or not text(c):
                    raise ValueError('Unsupported rowspan')
                carry = (text(c),span-1)
            if c.get('colspan','1')!='1':
                if len(cells)==1 and not parts:
                    # An explanatory full-width footer, never a price.
                    break
                raise ValueError('Unsupported colspan')
            parts.append(text(c))
        rows.append(parts)
    if carry:
        raise ValueError('Incomplete rowspan')
    return rows


TITLE = {'SKL':'isle of skye airfield', 'GUL':'goulburn airport', 'TRG':'tauranga city council',
         'OAM':'oamaru airport landing fees', 'TIU':'timaru district council'}


def html_profile(path, meta, issues):
    from lxml import html
    from document_router import decode
    doc=html.fromstring(decode(path.read_bytes()), parser=html.HTMLParser(no_network=True))
    code=meta['airport']
    title=clean(' '.join(doc.xpath('//title/text()')))
    if code not in TITLE or TITLE[code] not in title.lower():
        raise ValueError('Airport page title mismatch')
    rows=[]; evidence=[]
    notes=[text(n) for n in doc.xpath('//p|//li[not(ul) and not(ol)]') if len(text(n))<600]
    for i, t in enumerate(doc.xpath('//table'),1):
        cap=clean(' '.join(t.xpath('./caption//text()')))
        if code=='GUL' and not key(cap).startswith('schedule of charges'):
            continue
        try:
            cells=paired_grid(t) if code=='GUL' else grid(t)
        except ValueError as exc:
            issues.append({'issue':'INTL_TABLE_STRUCTURE','page':i,'detail':str(exc)})
            continue
        plan=profile_layout(code,cells,cap,path,meta,price)
        if not plan:
            continue
        kind,offset,order,reading=plan
        h=[cells[offset][j] for j in order]
        if kind=='dual':
            stamps=re.split(r'\beffective(?:\s+from)?\b\s*[:–-]?\s*',cap,flags=re.I)
            start=exact_date(stamps[1]) if len(stamps)==2 else UNKNOWN
        else:
            start=UNKNOWN
        relevant=[s for s in notes if re.search(r'double the landing fee|touch and go|training session|subject to separate agreement|approval notice|inclusive of GST|tow plane',s,re.I)]
        evidence.append({'table':i,'title':title,'caption':cap,'rows':cells,'notes':relevant})
        evidence[-1]['reading']=reading or dict(method='HEADER',columns=order,header_index=offset)
        for n,raw in enumerate(cells[offset+1:],offset+2):
            if not raw or list(map(key,raw))==list(map(key,cells[offset])): continue
            r=[raw[j] for j in order] if len(raw)==len(h) else []
            if kind=='dual' and len(r)==3 and not paired_rows([r],[0,1,2],price):
                issues.append({'issue':'GST_PAIR_MISMATCH','page':i,'row':n})
                continue
            if len(r)!=len(h) or not r[0]:
                issues.append({'issue':'INTL_ROW_REVIEW','page':i,'row':n});continue
            for col in ([1,2] if kind=='dual' else [2,3] if kind=='terminal_type' else [len(h)-1]):
                if r[col] in ('','-','—'):continue
                label=r[0];unit=None;tax='GST_INCLUDED';context=cap or h[0]
                currency='NZD'
                if kind=='landing':
                    currency='GBP';tax='INCLUDED'
                    if label.startswith('Per Landing '):unit='per landing'
                    elif label.startswith('Parking period for Aircraft') and '24 hour' in label:unit='per 24 h or part'
                elif kind=='dual':
                    currency='AUD';tax='GST_EXCLUDED' if col==1 else 'GST_INCLUDED'
                    if 'per tonne mtow' in key(label):unit='per tonne MTOW'
                    elif 'minimum charge' in key(label):unit='minimum'
                    elif 'flat fee per day' in key(label):unit='per day'
                    elif 'per movement' in label:unit='per movement'
                elif kind in ('weight','terminal_type'):
                    if 'non-payment' in label.lower():
                        continue
                    if re.match(r'^Maximum Take-?off Weight',label,re.I) and r[1] not in ('','-'):
                        label+=' · '+r[1]+' kg';unit='per landing'
                    elif label in ('Helicopters','Business Jet','Glider Tow Planes'):unit='per landing'
                    label='Landing · '+label
                    context=h[col]
                elif kind in ('nonregular','terminal'):
                    if not any('inclusive of GST' in s for s in relevant):tax=UNKNOWN
                    if kind=='terminal' and 'per passenger' in label:unit='per passenger'
                    if kind=='nonregular' and 'kgs' in label:unit='per landing'
                    context=h[0]+' · '+h[1]
                row=candidate(meta,(i,n,f'{i}.{n}.{order[col]+1}'),label,unit or '',r[col],currency,
                              tax=tax,context=context,doc_start=start,method='INTL_HTML',
                              conditions=' · '.join([h[col],*relevant]),note='Currency by source profile' if currency!='GBP' else '')
                if row:rows.append(row)
                else:issues.append({'issue':'INTL_ROW_REVIEW','page':i,'row':n,'column':order[col]+1})
    return rows,evidence


def tallinn(doc, meta, issues):
    first=clean(doc[0].get_text())
    m=re.search(r'Valid from (\d{2}\.\d{2}\.\d{4})\b',first)
    if 'AS Tallinna Lennujaam' not in first or not m:raise ValueError('Tallinn document title/date')
    start=exact_date(m[1])
    rows=[]; inside=False
    if start==UNKNOWN:raise ValueError('Invalid start date')
    for i,p in enumerate(doc,1):
        raw=p.get_text()
        # A combined document covers several airports on the SAME page.
        a=re.search(r'(?m)^7\.\s+Tallinn airport charges\s*$',raw)
        b=re.search(r'(?m)^8\.\s+Kuressaare airport',raw)
        if a:
            if inside:raise ValueError('Repeated Tallinn section')
            inside=True
        if not inside:continue
        if re.search(r'(?m)^8\.\s',raw) and not b:
            raise ValueError('Unexpected airport after Tallinn')
        lo=p.search_for('Tallinn airport charges')[-1].y1 if a else 0
        hi=p.search_for('Kuressaare airport')[0].y0 if b else p.rect.height
        section_text=clean(raw[a.end() if a else 0:b.start() if b else None])
        for j,t in enumerate(p.find_tables().tables,1):
            if not lo<=t.bbox[1]<t.bbox[3]<=hi:continue
            cells=[[clean(x) for x in line] for line in t.extract()]
            if not cells:continue
            for n,r in enumerate(cells,1):
                if len(r)<2:continue
                label=r[0];unit=None;condition='';section=''
                if label=='Landing charge' and cells[0]==['','Charge per ton/EUR']:
                    if not re.search(r'every 1000 kgs of maximum take-off weight or a part thereof',section_text):
                        issues.append({'issue':'INTL_ROW_REVIEW','page':i,'row':n});continue
                    unit='per tonne MTOW';section='7.1';condition='Per started 1,000 kg MTOW'
                elif label in ('Local passenger','Transfer passenger'):
                    unit='per departing passenger';section='7.2'
                elif label.startswith('Charge for a disabled passenger'):
                    unit='per departing passenger';section='7.3'
                elif label=='Security charge per passenger':
                    unit='per departing passenger';section='7.4'
                elif label in ('Based aircraft','Non-based aircraft') and len(r)==3 and cells[0][1:] == ['Parking charge unit rate','Minimum parking charge per 24 hours']:
                    if not price(r[2],'EUR') or 'per every started 24-hour period' not in section_text:
                        issues.append({'issue':'INTL_ROW_REVIEW','page':i,'row':n});continue
                    unit='per started tonne MTOW / started 24 h';section='7.5'
                    condition='Minimum per 24 h: '+r[2]+' · See exemptions and discount in §7.5'
                    label='Aircraft parking · '+label
                if unit:
                    if not re.search(r'(?<![0-9])'+re.escape(section)+r'\b',section_text):
                        raise ValueError('Missing Tallinn subsection '+section)
                    if section in ('7.2','7.3','7.4'):
                        condition='See passenger eligibility and exemptions in §'+section
                    if section!='7.1' and not r[1].endswith(' EUR'):
                        issues.append({'issue':'INTL_ROW_REVIEW','page':i,'row':n});continue
                    row=candidate(meta,(i,n,f'{j}.{n}'),label,unit,r[1],'EUR',doc_start=start,
                                  context='Tallinn · §'+section,conditions=condition,method='INTL_PDF',bbox=t.bbox)
                    if row:rows.append(row)
                    else:issues.append({'issue':'INTL_ROW_REVIEW','page':i,'row':n})
        if b:return rows
    raise ValueError('Tallinn section boundary missing')


def turin(doc,meta,issues):
    rows=[]
    for i,p in enumerate(doc,1):
        if 'AIRPORT CHARGES TURIN AIRPORT' not in clean(p.get_text()):continue
        blocks=p.get_text('blocks')
        words=p.get_text('words')
        years=None;section=None
        header_ends=[]
        for ix,block in enumerate(blocks):
            lines=[clean(s) for s in block[4].splitlines() if clean(s)]
            if len(lines)==4 and lines[:2]==['Products','Charges'] and all(re.fullmatch(r'20\d\d',v) for v in lines[2:]):
                years=lines[2:]
                header_ends=[w[2] for w in words if w[5]==block[5] and w[4] in years]
                if len(header_ends)!=2 or header_ends[0]>=header_ends[1]:raise ValueError('Unexpected year order')
                if int(years[1])!=int(years[0])+1:raise ValueError('Unexpected year columns')
                continue
            if not years or not lines:continue
            if len(lines)==1 and re.fullmatch(r'(Passengers charges|Take-off and landing (SUMMER|WINTER))( \(\*+\))?',lines[0]):
                section=lines[0];continue
            if not section:continue
            if not lines[0].startswith('€/'):
                section=None;continue
            # Verify horizontal alignment of the two prices with their respective year columns.
            block_words=[w for w in words if w[5]==block[5]]
            if len(lines)%3 or not all(s.startswith('€/') for s in lines[::3]):
                issues.append({'issue':'INTL_ROW_REVIEW','page':i,'row':ix+1});continue
            for n in range(0,len(lines),3):
                basis,*rates=lines[n:n+3]
                anchors=[w for w in block_words if w[6] in (n+1,n+2)]
                if (len(anchors)!=2 or [w[4] for w in anchors]!=rates
                        or abs(anchors[0][1]-anchors[1][1])>=1.5
                        or any(abs(w[2]-x)>5 for w,x in zip(anchors,header_ends))
                        or not all(price(v,'EUR') for v in rates)):
                    issues.append({'issue':'INTL_ROW_REVIEW','page':i,'row':ix+1});continue
                for year,rate,anchor in zip(years,rates,anchors):
                    row=candidate(meta,(i,ix+1,f'{ix+1}.{n//3+1}.{year}'),section+' · '+basis, basis[2:],rate,'EUR',
                                  context='Turin · '+year,conditions=year+' · '+section+' · '+basis+' · See tariff footnotes',
                                  method='INTL_PDF',bbox=block[:4])
                    row['rate_bbox']=list(anchor[:4])
                    rows.append(row)
    return rows


def essendon(doc,meta,issues):
    full=clean(' '.join(p.get_text() for p in doc))
    m=re.search(r'Essendon Fields Airport on and from (\d{1,2}(?:st|nd|rd|th)? [A-Za-z]+ \d{4})',full)
    if not m or 'Essendon Fields Aerodrome Charges' not in full:raise ValueError('Essendon title/date')
    tax='GST_EXCLUDED' if 'The above fees do not include GST.' in full else UNKNOWN
    rows=[];active=False
    for ix,block in enumerate(doc[0].get_text('blocks'),1):
        lines=[clean(s) for s in block[4].splitlines() if clean(s)]
        if lines==['Movement Type','Rate','Unit','Minimum']:active=True;continue
        if not active or not lines or lines==['Charge']:continue
        if lines[0]=='Aircraft Parking Fees':break
        if len(lines)!=4 or not lines[2].startswith('Per ') or not price(lines[3],'AUD'):
            issues.append({'issue':'INTL_ROW_REVIEW','page':1,'row':ix});continue
        row=candidate(meta,(1,ix,ix),lines[0],lines[2],lines[1],'AUD',tax=tax,
                      context='Landing Fees',conditions='Minimum charge '+lines[3]+' AUD',
                      doc_start=exact_date(m[1]),method='INTL_PDF',bbox=block[:4],note='Currency by source profile')
        if row:rows.append(row)
        else:issues.append({'issue':'INTL_ROW_REVIEW','page':1,'row':ix})
    return rows


def extract_profile(path,meta):
    issues=[]
    readers={'TLL':tallinn,'TRN':turin,'MEB':essendon}
    try:
        if path.suffix=='.html':
            rows,evidence=html_profile(path,meta,issues)
        elif path.suffix=='.pdf' and meta['airport'] in readers:
            import pymupdf
            with pymupdf.open(path) as doc:
                evidence=[{'page':i,'text':p.get_text(),'method':'INTL_PDF'} for i,p in enumerate(doc,1)]
                rows=readers[meta['airport']](doc,meta,issues)
        else:raise ValueError('Unexpected airport format')
        issues.append({'issue':'INTL_SCOPE_REVIEW' if rows else 'INTL_LAYOUT_CHANGED'})
        return rows,issues,evidence
    except Exception as exc:
        return [],[{'issue':'INTL_LAYOUT_CHANGED','detail':str(exc)}],[]
