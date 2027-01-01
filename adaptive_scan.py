"""Calibrate a second reading on the printed cells of the current scan only."""
from collections import Counter
import re
import numpy as np
from scan_digits import read_at_threshold, canonical_numeric, read_cell_english
from tariff_parser import valid_date

THRESHOLDS = (155, 165, 175, 185, 195, 205, 215, 220, 225, 230)


def printed_date(value):
    compact = re.sub(r'\s*\.\s*', '.', value.strip())
    if re.fullmatch(r'\d{2}\.\d{2}\.\d{4}', compact) and valid_date(compact) != 'UNKNOWN':
        return compact
    return ''


def isolated(image, box, threshold, tessdata):
    """Separate touching digits and rerun Tesseract at a different aspect ratio."""
    from PIL import Image
    x, y, right, bottom = box
    pixels = np.asarray(image.crop((x+7, y+7, right-7, bottom-7)))
    ink = pixels < threshold
    spans = np.flatnonzero(np.diff(np.r_[False, ink.any(axis=0), False])).reshape(-1, 2)
    chars = [np.pad(ink[:, a:b], ((0,0),(1,1))) for a,b in spans
             if b-a >= 2 and ink[:,a:b].sum() >= 6]
    if not 2 <= len(chars) <= 16:
        return ''
    strip = Image.fromarray(np.where(np.concatenate(chars, axis=1),0,255).astype('uint8'))
    strip = strip.resize((strip.width*3, strip.height*2))
    from PIL import ImageOps
    return read_cell_english(ImageOps.expand(strip,border=8,fill=255),
                             (3,3,strip.width+12,strip.height+13),tessdata)


def local_edges(image, xs, cell):
    """Follow skewed vertical rules independently in each printed row."""
    y, b = cell['y0']+5, cell['y1']-5
    if b-y < 20:
        return None
    edges = []
    for x in xs:
        left, right = max(0,x-18), min(image.width,x+19)
        col = np.asarray(image.crop((left,y,right,b)))
        hits = np.flatnonzero((col < 180).mean(axis=0) >= .7)
        if not len(hits) or hits[-1]-hits[0]>7:
            return None
        edges.append(left+int(round(hits.mean())))
    return edges if all(b-a>=30 for a,b in zip(edges,edges[1:])) else None


def refine(rows, cells, xs, start, images, tessdata, bounded, *, follow_rules=False):
    """Re-read identifiers, dates and broken amounts. Never generate an ID
    from its neighbours. Only use IDs printed in the individual cell.
    """
    clean, image = images
    local = {i:local_edges(image,xs,cells[i]) for i in range(start,len(rows))} if follow_rules else {}
    def box(i, col):
        edges=local.get(i) or xs
        # The local line centre is more precise. Keep a five-pixel inset.
        inset=2 if local.get(i) else 0
        return edges[col]-inset,cells[i]['y0']-inset,edges[col+1]+inset,cells[i]['y1']+inset

    readings = {}
    def read(i, col):
        if (i,col) not in readings:
            x,y,r,b = box(i,col)
            if r-x < 28 or b-y < 26:
                return {}
            pix = np.asarray(image.crop((x+7,y+7,r-7,b-7)))
            readings[i,col] = {t:read_at_threshold(pix,t) for t in THRESHOLDS}
        return readings[i,col]

    parsers = {0:lambda s:canonical_numeric(s,'ITEM'),
               3:lambda s:canonical_numeric(s,'AMOUNT'),4:printed_date}
    scores = Counter()
    training = []
    eligible = [i for i in range(start,len(rows)) if len(rows[i])==6 and
                rows[i][1] and rows[i][2] and re.search(r'\d',rows[i][3]) and (local.get(i) if follow_rules else bounded(i))]
    # Rank by agreement on *other* readable cells. Poor pages keep the
    # standard reader. Values are never transferred between cells or pages.
    for i in eligible:
        for col, normalize in parsers.items():
            text = normalize(rows[i][col])
            if not text:
                continue
            hits = [t for t,s in read(i,col).items() if normalize(s)==text]
            if len(hits)>=2:
                scores.update(hits)
                training.append((i,col,hits))
    if len({i for i,_,_ in training}) < 3:
        return {}
    corrections = []
    def agreed(i,col):
        normalize=parsers[col]
        ranks=scores.copy()
        for row,_,hits in training:
            if row==i:
                ranks.subtract(hits)
        ranked=[normalize(read(i,col).get(t,'')) for t,v in ranks.most_common() if v>=2]
        votes=Counter(v for v in ranked if v)
        if not votes:
            return ''
        value,count=votes.most_common(1)[0]
        if count<2 or count<=sum(votes.values())-count or value not in ranked[:4]:
            return ''
        return value

    def change(i,col,value,basis):
        corrections.append(dict(row=i+1,column=col+1,original=rows[i][col],
                                value=value,basis=basis,bbox=cells[i]['cells'][col]['bbox']))
        if follow_rules:
            corrections[-1].update(rule_centres=local[i])
        rows[i][col]=value

    def retry(i,col,target):
        norm=parsers[col]
        hits=0
        for t in (205,225,195,220,175,230,215,185,165,155):
            if follow_rules and col==0:
                try:
                    if norm(isolated(image,box(i,col),t,tessdata))==target:
                        hits+=1
                        if hits>=2:
                            return True
                except (OSError,ValueError,RuntimeError,TypeError):
                    return False
                continue
            if norm(read(i,col).get(t,''))!=target:
                continue
            try:
                if norm(isolated(image,box(i,col),t,tessdata))==target:
                    return True
            except (OSError,ValueError,RuntimeError,TypeError):
                return False
        return False

    printed = {i:agreed(i,0) for i in range(start,len(rows)) if rows[i][0] or i in eligible}
    unique = Counter(printed.values())
    original_ids = Counter(parsers[0](r[0]) for r in rows[start:])
    for i in eligible:
        r=rows[i]
        amount=agreed(i,3)
        prior=parsers[3](r[3])
        # An OCR artefact can trail an amount near a rule. The independent
        # cell reads must reproduce the full price, including the separator.
        noisy=re.fullmatch(r'[\d., |]+(?:\]| [a-zа-я]{1,2}(?: [a-zа-я]{1,2})?)?',r[3],re.I)
        if (amount and not prior and noisy and retry(i,3,amount)):
            change(i,3,amount,'GLYPH_AND_SPACED_OCR')
            prior=amount
        date=printed_date(r[4])
        if date and r[4]!=date:
            change(i,4,date,'DATE_SPACING')
        elif not date and (d:=agreed(i,4)) and retry(i,4,d):
            change(i,4,d,'GLYPH_AND_SPACED_OCR')
        code=printed.get(i,'')
        old=parsers[0](r[0])
        if not code or old==code or unique[code]!=1 or original_ids[code] or not prior:
            continue
        parent,_,leaf=code.rpartition('.')
        if not parent or not leaf or not int(leaf):
            continue
        # A conflicting valid ID can only be a truncated prefix/suffix.
        if old and not (code.startswith(old+'.') or code.endswith('.'+old)
                        or code.replace('.','')==old.replace('.','')):
            continue
        siblings=[printed.get(j,'') for j in (i-1,i+1)]
        supported=any(v.rpartition('.')[0]==parent and abs(int(v.rpartition('.')[2])-int(leaf))==1
                      for v in siblings if v)
        parent_seen=any(printed.get(j)==parent or
                        (follow_rules and not rows[j][2] and not rows[j][3]
                         and parsers[0](rows[j][0])==parent)
                        for j in range(start,i) if j not in eligible)
        exact_digits=re.sub(r'[^0-9]','',r[0])==code.replace('.','')
        if not (supported or parent_seen or exact_digits):
            continue
        # Faint zeroes may split into two vertical strokes. Require the
        # exact printed amount with two thresholds plus a second OCR pass.
        if amount!=prior:
            if (not prior or list(map(parsers[3],read(i,3).values())).count(prior)<2
                    or not retry(i,3,prior)):
                continue
            amount=prior
        if retry(i,0,code):
            basis='GLYPH_AND_SPACED_OCR'
        else:
            # Faded dots can defeat the language model. Require both the
            # printed heading and an adjacent sibling, plus both rasters.
            if not ((supported and parent_seen or exact_digits and supported) and amount==prior):
                continue
            x,y,right,b=box(i,0)
            pix=np.asarray(clean.crop((x+7,y+7,right-7,b-7)))
            checks=[parsers[0](read_at_threshold(pix,t)) for t in THRESHOLDS]
            if checks.count(code)<3 or len(set(checks)-{''})!=1:
                continue
            basis='TWO_RASTERS_AND_SECTION'
        if follow_rules and old and not (parent_seen and supported and code.endswith('.'+old)):
            continue
        change(i,0,code,basis)
    result=dict(training_cells=len(training),threshold_scores=dict(scores),corrections=corrections)
    def lost_prefix(i):
        current=parsers[0](rows[i][0])
        if not current or '.' not in current:
            return False
        head=current.rpartition('.')[0]
        return any(parsers[0](rows[j][0]).rpartition('.')[0].endswith('.'+head)
                   for j in (i-1,i+1) if start<=j<len(rows))
    if not follow_rules and any(r[1] and r[2] and re.search(r'\d',r[3]) and
            (not parsers[0](r[0]) or not parsers[3](r[3]) or not printed_date(r[4]) or lost_prefix(i))
            for i,r in enumerate(rows[start:],start)):
        retry_rows=[r.copy() for r in rows]
        second=refine(retry_rows,cells,xs,start,images,tessdata,bounded,follow_rules=True)
        for correction in second.get('corrections',[]):
            i,j=correction['row']-1,correction['column']-1
            if j!=0 and parsers[j](rows[i][j]):
                continue
            rows[i][j]=correction['value']
            corrections.append(correction)
        result['local_training_cells']=second.get('training_cells',0)
    return result


def reread_text(rows, cells, xs, start, images, tessdata, words, audit):
    """Retry suspicious text in isolation. Keep original words and coordinates."""
    from scan_table import read_words_embedded, text_of, cell_words
    from PIL import ImageOps
    clean, original = images
    corrections = audit.setdefault('corrections',[])
    def replace(i,j,value,basis):
        corrections.append(dict(row=i+1,column=j+1,original=rows[i][j],value=value,
                                basis=basis,bbox=cells[i]['cells'][j]['bbox']))
        rows[i][j]=value

    def alternatives(i,j):
        edges=xs[j:j+2]
        left,right=local_edges(original,edges,cells[i]) or edges
        crop=original.crop((left+7,cells[i]['y0']+5,right-7,cells[i]['y1']-5))
        if min(crop.size)<10 or crop.width*crop.height>500000:
            return []
        def read(view):
            # In a single isolated column, use the OCR engine's line order.
            # Sorting by word-box centres interleaves tightly spaced lines.
            result=read_words_embedded(ImageOps.expand(view,border=24,fill=255),tessdata)
            return ' '.join(t['text'] for t in result).strip()
        try:
            values=[read(crop),read(crop.resize((2*crop.width,2*crop.height)))]
            if not values[0] or values[0]!=values[1]:
                values.append(read(crop.point(lambda v:0 if v<190 else 255)))
            return values
        except (OSError,ValueError,RuntimeError,TypeError):
            return []

    def text_consensus(primary, alternatives):
        from difflib import SequenceMatcher
        if not alternatives:
            return ''
        def similarity(a,b):
            return SequenceMatcher(None,a.casefold(),b.casefold(),autojunk=False).ratio()
        # A cleaner alternate must have another supporting cell read.
        candidates=[]
        for j,value in enumerate(alternatives):
            if len(value)<6 or len(value)<len(primary)*.5 or len(value)>max(150,len(primary)*3):
                continue
            if len(value)>750:
                continue
            peers=[similarity(value,v) for k,v in enumerate(alternatives) if k!=j and v]
            if not peers or max(peers)<.87 or (len(value)>len(primary)*2 and max(peers)<.94):
                continue
            noise=len(re.findall(r'(?:^| )[^a-zA-Zа-яА-Я0-9 ]+(?= |$)',value))
            score=sum(peers)+.3*similarity(primary,value)-noise*.08
            if primary.split()[0]==value.split()[0]:score+=.08
            candidates.append((score,value))
        return max(candidates)[1] if candidates else ''

    def digit(word):
        x,y,r,b=word['box']
        pix=np.asarray(original.crop((x-5,y-5,r+6,b+5)))
        seen=[read_at_threshold(pix,t) for t in (170,185,195,205,215,225)]
        choices={v for v in seen if re.fullmatch('[0-9]',v)}
        if len(choices)==1 and seen.count(next(iter(choices)))>=3:
            return next(iter(choices))
        return ''

    embedded=any(w.get('backend')=='PYMUPDF_TESSERACT' for w in words)
    for i in range(start,len(rows)):
        row=rows[i]
        if len(row)!=6 or not row[1]:
            continue
        if not row[2] and not row[3] and row[0] and not canonical_numeric(row[0],'ITEM'):
            # Numbered section headings have no price. Never invent them from child IDs.
            pix=np.asarray(original.crop((xs[0]+7,cells[i]['y0']+7,xs[1]-7,cells[i]['y1']-7)))
            values=[canonical_numeric(read_at_threshold(pix,t),'ITEM') for t in THRESHOLDS]
            votes={s for s in values if s}
            if len(votes)==1:
                code=next(iter(votes))
                if values.count(code)>=4 and any(canonical_numeric(r[0],'ITEM').startswith(code+'.') for r in rows[i+1:i+4]):
                    replace(i,0,code,'SECTION_AND_CHILD')
        if not row[3]:
            continue
        label=row[1]
        sub=cell_words(words,xs[1],cells[i]['y0'],xs[2],cells[i]['y1'])
        if re.search(r'за \| ',label) and any(w['text']=='|' and digit(w)=='1' for w in sub):
            replace(i,1,label.replace('за | ','за 1 ',1),'PRINTED_QUANTITY')
        elif re.fullmatch(r'[^а-яА-Яa-zA-Z0-9]-\d{2,4}',label):
            # Require matching equipment number plus two new character reads.
            options=Counter(x for x in alternatives(i,1) if re.fullmatch('[А-ЯA-Z]'+label[1:],x))
            if len(options)==1 and max(options.values())>=2:
                replace(i,1,next(iter(options)),'ISOLATED_MODEL')
        elif (embedded and len(label)>=6 and cells[i]['y1']-cells[i]['y0']>=70
              and not re.search(r'за [1|] ',label)):
            value=text_consensus(label,alternatives(i,1))
            if value and value!=label:
                replace(i,1,value,'ISOLATED_TEXT_CONSENSUS')
        # Normalize only visually equivalent letters in this explicit unit.
        if re.fullmatch(r'[РP][УY][БB][-–][ВB][СC]',row[2],re.I) and row[2]!='РУБ-ВС':
            replace(i,2,'РУБ-ВС','UNIT_SCRIPT')
        if row[2].endswith(' |') and row[2][:-2].casefold() in ('единица','час','пассажир'):
            replace(i,2,row[2][:-2],'UNIT_RULE')
        unit_key=lambda text:re.sub('[. ]','',text.casefold().translate(str.maketrans('mb','мв')))
        if (unit_key(row[2]) in ('руб/тгмвм','руб/гмвм') or
                re.fullmatch(r'ква[^д]ратный метр',row[2],re.I)):
            options=alternatives(i,2)
            matches={x for x in options if unit_key(x) in ('квадратныйметр','руб/тмвм')}
            if len(matches)==1:
                text=next(iter(matches))
                if row[2]!=text and (options.count(text)>=2 or sum(unit_key(r[2])==unit_key(text) for r in rows)>=2):
                    replace(i,2,text,'ISOLATED_UNIT')
        elif (embedded or row[2].casefold() in ('лир','py6/nacc')) and len(row[2])<40 and not re.fullmatch(
                r'(?:единица|час|сутки|пассажир|человек|штука|руб/пасс\.?|место|месяц|литр|лист|кубический метр|квадратный метр|минута|тонна|рулон|килограмм|пачка|РУБ-(?:ВС|ЕД|ТРАП|МИН-ТРАП))',row[2],re.I):
            options=alternatives(i,2)
            matches=[x for x in options if re.fullmatch(
                r'(?:единица|час|сутки|пассажир|человек|штука|руб/пасс\.?|место|месяц|литр|лист|кубический метр|квадратный метр|минута|тонна|рулон|килограмм|пачка|РУБ-(?:ВС|ЕД|ТРАП|МИН-ТРАП))',x,re.I)]
            if matches and len(set(matches))==1 and len(matches)>=2 and matches[0]!=row[2]:
                replace(i,2,matches[0],'ISOLATED_UNIT')
        # A detached, raised, final digit is a reference, not a prefix in the name.
        if len(sub)>=4:
            last=max(sub,key=lambda w:w['box'][2])
            x,y,r,b=last['box']
            main=[w for w in sub if w is not last and w['text'] not in (':',';')]
            if len(main)<3:continue
            top=min(w['box'][1] for w in main)
            if (len(last['text'])==1 and y+5<top and b<top+0.55*np.median(
                    [w['box'][3]-w['box'][1] for w in main]) and (n:=digit(last))):
                audit.setdefault('markers',[]).append(dict(row=i+1,number=n,box=last['box'],
                                                           label=text_of(main),original=row[1]))


def attach_periods(records, evidence):
    """Resolve unambiguous numbered notes from the same PDF, including on later pages."""
    from tariff_parser import doc_date
    dates=r'(\d{1,2}\s+[а-яё]+\s+\d{4})\s*(?:года|г\.)?'
    rule=re.compile(r'(?<!\S)([1-9])\.\s+Тариф применяется в период\s*с\s+'+dates+
                    r'\s+по\s+'+dates+r'\s+включительно\b[^.]{0,350}\.',re.I)
    notes={}
    for page in evidence:
        for match in rule.finditer(page.get('text','')):
            n,a,b=match.groups()
            begin,end=[doc_date('вводится с '+s) for s in (a,b)]
            if 'UNKNOWN' not in (begin,end) and begin<=end:
                notes.setdefault(n,[]).append((page['page'],begin,end,match.group()))
    by_pos={(r['page'],r['row']):r for r in records if r.get('extraction_method')=='OCR_GRID'}
    for page in evidence:
        for marker in page.get('adaptive_read',{}).get('markers',[]):
            matches=notes.get(marker['number'],[])
            rec=by_pos.get((page['page'],marker['row']))
            if not rec or len(matches)!=1 or matches[0][0]<page['page']:
                continue
            p,begin,end,source=matches[0]
            marker.update(note_page=p,start=begin,end=end,text=source)
            rec['label']=marker['label']
            rec['conditions']=' '.join(filter(None,[rec.get('conditions'),f'Стр. {p}, примечание {source}']))


def reread_header(image,cells,xs,i,tessdata):
    """Retry the physical heading instead of inheriting currency/date from page one."""
    from PIL import ImageOps
    from scan_table import read_words_embedded, text_of, scanned_header
    if i<0 or len(xs)!=7:
        return None
    titles=[]
    for left,right in zip(xs,xs[1:]):
        sub=image.crop((left+7,cells[i]['y0']+5,right-7,cells[i]['y1']-5))
        if min(sub.size)<10 or sub.width*sub.height>500000:
            return None
        titles.append(text_of(read_words_embedded(ImageOps.expand(sub,border=18,fill=255),tessdata)))
    header=scanned_header(titles)
    if header and header['date']==4 and header['currency']!='UNKNOWN':
        return header,titles


def crosscheck_cells(rows, cells, xs, start, image, tessdata, audit):
    """Check even plausible OCR numbers against the ruled cell, not a price range."""
    from scan_table import read_words_embedded, text_of
    from PIL import ImageOps
    normalize = {0:lambda s:canonical_numeric(s,'ITEM'),
                 3:lambda s:canonical_numeric(s,'AMOUNT'),4:printed_date}
    ids=Counter(normalize[0](r[0]) for r in rows[start:])
    changes=audit.setdefault('corrections',[])
    for i in range(start,len(rows)):
        row=rows[i]
        if not row[1] or not row[2] or not re.search(r'\d',row[3]):
            continue
        y,b=cells[i]['y0'],cells[i]['y1']
        for col in (3,4,0):
            norm=normalize[col]
            prior=norm(row[col])
            if col==4 and prior:
                continue
            if col==3 and re.search(r'[%+*/×=]|(?:мин|макс|от|до|за|или)\b',row[3],re.I):
                continue
            if col==0 and (not normalize[3](row[3]) or not printed_date(row[4])):
                continue
            edges=local_edges(image,xs[col:col+2],cells[i])
            if not edges:
                continue
            x,right=edges
            crop=image.crop((x+5,y+5,right-5,b-5))
            if crop.width*crop.height>250000:
                continue
            pix=np.asarray(crop)
            votes=Counter(norm(read_at_threshold(pix,t)) for t in THRESHOLDS)
            votes.pop('',None)
            if not votes:
                continue
            target,hits=votes.most_common(1)[0]
            if target==prior or hits<3 or len(votes)>1 and hits==votes.most_common(2)[1][1]:
                continue
            if col==0:
                parent,_,leaf=target.rpartition('.')
                if not parent or ids[target] or not int(leaf):
                    continue
                context=[normalize[0](r[0]) for r in rows[max(start,i-2):i]+rows[i+1:i+3]]
                adjacent=any(t and (t==parent or (t.rpartition('.')[0]==parent and
                             abs(int(t.rpartition('.')[2])-int(leaf))==1)) for t in context)
                if i>start and not rows[i-1][2] and not rows[i-1][3]:
                    heading=rows[i-1][0].split()
                    if heading and normalize[0](heading[0])==parent:
                        adjacent=True
                if not adjacent and (prior or hits<7):
                    continue
            # A different valid amount needs overwhelming agreement and a second
            # OCR layout. Retain the old reading and the physical boundaries.
            if prior and (hits < (8 if col==3 else 7) or votes[prior]):
                continue
            def plain(scale):
                cut=crop.resize((crop.width*scale,crop.height*scale)) if scale>1 else crop
                return norm(text_of(read_words_embedded(ImageOps.expand(cut,border=24,fill=255),tessdata)))
            if col==0 and hits>=6:
                agrees=sum(norm(isolated(image,(x-2,y-2,right+2,b+2),t,tessdata))==target
                           for t in (195,205,220,225))
                if agrees<2 or prior and agrees<3:
                    continue
            elif plain(1)!=target or plain(2)!=target:
                continue
            if col==3 and prior and any(norm(isolated(image,(x-2,y-2,right+2,b+2),t,tessdata))!=target
                                        for t in (195,205,220)):
                continue
            if col==0:
                ids[prior]-=1
                ids[target]+=1
            changes.append(dict(row=i+1,column=col+1,original=row[col],value=target,
                                basis='LOCAL_CELL_CONSENSUS',glyph_hits=hits,rule_centres=edges,
                                bbox=cells[i]['cells'][col]['bbox']))
            row[col]=target
