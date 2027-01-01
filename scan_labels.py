"""Re-read service descriptions in ruled Russian price lists from their own pixels."""
from collections import Counter
import re
from difflib import SequenceMatcher

import numpy as np
from PIL import Image

from adaptive_scan import local_edges
from scan_digits import read_at_threshold, canonical_numeric


def spans(mask):
    return np.flatnonzero(np.diff(np.r_[False,mask,False])).reshape(-1,2).tolist()


def read_digits(pixels, pattern):
    values = [read_at_threshold(pixels, t) for t in (165, 170, 180, 190, 200, 215)]
    choices = {s for s in values if re.fullmatch(pattern,s)}
    if len(choices)==1:
        chosen = choices.pop()
        if values.count(chosen)>=4:
            return chosen
    return ''


def separate_note(crop):
    """Look for a detached raised 1–2 digit marker after the last text line."""
    a = np.asarray(crop)
    ink = a < 175
    lines = [(y,b) for y,b in spans(ink.sum(axis=1)>1) if b-y>=13]
    if not lines:
        return crop, ''
    y,b = lines[-1]
    glyphs = []
    for x,r in spans(ink[y:b].any(axis=0)):
        v = ink[y:b,x:r]
        if r-x>1 and v.sum()>=8:
            yy = np.flatnonzero(v.any(axis=1))
            glyphs.append((x,r,int(yy[0]),int(yy[-1])+1))
    if len(glyphs)<5:
        return crop,''
    baseline = np.median([g[3] for g in glyphs[:-2]])
    for n in (2,1):
        tail = glyphs[-n:]
        left,right = tail[0][0],tail[-1][1]
        if (left-glyphs[-n-1][1]<5 or right-left>48
                or any(top>4 or bottom>baseline*.72 or bottom-top<12 for _,_,top,bottom in tail)):
            continue
        num = read_digits(a[max(0,y-3):b,max(0,left-3):right+3], r'[1-9][0-9]?')
        if len(num)==n:
            view = crop.copy()
            view.paste(255,(left,y,right,b))
            return view,num
    return crop,''


def column_read(parts, tessdata, language='rus', scale=1, threshold=None):
    """Batch independent cutouts, keeping wide white gutters between successive cells."""
    from scan_table import read_words_embedded
    if not parts:
        return {}
    width = max(v.width for v in parts.values())+56
    height = sum(v.height+64 for v in parts.values())
    if width*height*scale**2>12_000_000:
        mid=len(parts)//2
        if not mid:
            return {}
        pairs=list(parts.items())
        return {k:v for batch in [pairs[:mid],pairs[mid:]] for k,v in
                column_read(dict(batch),tessdata,language,scale,threshold).items()}
    strip=Image.new('L',(width,height),255)
    y=32
    bands={}
    for i,cut in parts.items():
        strip.paste(cut,(28,y))
        bands[i]=(y,y+cut.height)
        y+=cut.height+64
    if threshold:
        strip=strip.point(lambda p: 0 if p<threshold else 255)
    if scale!=1:
        strip=strip.resize((round(width*scale),round(height*scale)))
    if strip.getextrema()[0]>=200:
        return {}
    tokens=read_words_embedded(strip,tessdata,language)
    result={}
    for i,(y,b) in bands.items():
        words=[]
        for token in tokens:
            x,t,r,h=(round(v/scale) for v in token['box'])
            if not (y<=(t+h)/2<b and y-16<=t and h<=b+16):
                continue
            word=token['text']
            if word in {'|','I','І','l'}:
                # A misread vertical stroke is not necessarily a quantity.
                # Check the ink in the word itself, with no neighbour text.
                glyph=parts[i].crop((x-32,t-y-4,r-24,h-y+4))
                if read_digits(np.asarray(glyph),'1')=='1':
                    word='1'
            words.append(word)
        result[i]=' '.join(words)
    return result


def view_for(image,xs,c,j):
    edges=xs[j:j+2]
    left,right=local_edges(image,edges,c) or edges
    if right-left<=20 or c['y1']-c['y0']<=20:
        return None
    return image.crop((left+5,c['y0']+5,right-5,c['y1']-5))


def model_list(s):
    """Repeated model codes, potentially with Cyrillic lookalikes of Latin letters."""
    return len(re.findall(r'(?<!\w)[A-Za-zА-Яа-я]{1,4}[-. ]\s*\d{2,4}',s))>=2


def language_for(s,bilingual):
    if model_list(s) and len(re.findall(r'[а-яё]{4,}',s))<2:
        return 'eng'
    if bilingual or re.search('[a-zA-Z]{2,}[A-Z]|[A-Z]{2,}|[A-Z][a-z]+ [A-Z][a-z]+',s):
        return 'rus+eng'
    return 'rus'


def suspicious(s):
    return not s or bool(re.search(
        r'[?^|=\[\]{}]|[A-Za-zА-Яа-яё]-\d{2,} \d\b|[а-яё]{3,}[А-ЯЁ]\b|[а-яё]{4,}\d|[а-яё][a-z]|[a-z][а-яё]|\b([а-яё]{3,})\s+\1\b|\b[a-z]{2,}\b.*\b[а-яё]{3,}\b.*\b[a-z]{2,}\b',
        s)) or s.count('(')!=s.count(')')


def resolve(primary, first, second, third=''):
    """Only copy a reading that was produced from the cell. Never complete
    missing words or numbers from a neighbouring tariff."""
    options = [s for s in (first,second,third) if s]
    if primary and primary==first and not second and not suspicious(primary):
        return primary,'AGREED'
    if not options:
        return primary,'CHECK'
    votes=Counter(options)
    repeated, count=votes.most_common(1)[0]
    if count>=2:
        if len(repeated)<len(primary)*.50 and not suspicious(primary):
            return primary,'CHECK'
        return repeated,'CHECK' if suspicious(repeated) else 'AGREED'
    if primary in votes and not suspicious(primary):
        return primary, 'AGREED' if all(re.findall(r'\d+',v)==re.findall(r'\d+',primary) for v in options) else 'CHECK'
    # Close alternatives can improve a broken first pass. Do not rank
    # materially different quantities, units or equipment codes by text similarity.
    if len(options)>=2 and len({tuple(re.findall(r'\d+',s)) for s in options})==1:
        def score(s):
            matches=[SequenceMatcher(None,s,t,autojunk=False).ratio() for t in options if t!=s]
            return sum(matches)/len(matches)-.1*suspicious(s)
        best=max(options,key=score)
        if score(best)>=.85 and len(best)>=len(primary)*.55:
            return best,'CHECK'
    return primary,'CHECK'


def quantities(s):
    return re.findall(r'\d+',s)


def isolated_retry(crop, primary, proposal, tessdata, language, vocabulary):
    """Retry a difficult cell in isolation to avoid Tesseract learning
    punctuation and letter shapes from adjacent rows. Take complete readings only."""
    alternatives=Counter()
    for scale,threshold in [(.88,None),(1.1,None),(1,218)] if language=='eng' else [
            (1.1,200),(1.55,None),(.88,None),(1.35,170),(1.22,183)]:
        val=column_read({0:crop},tessdata,language,scale,threshold).get(0,'')
        if not val or suspicious(val) or len(val)<len(primary)*.55:
            continue
        alternatives[val]+=1
        if alternatives[val]<2:
            continue
        old,state=proposal
        if (old!=val and quantities(old)!=quantities(val) and not suspicious(old)
                and quantities(old)==quantities(primary) and not (model_list(val) and len(val)>len(old)*1.3)):
            return old,'CHECK'
        if state=='AGREED' and old!=val:
            # A common word in this table can break a tie, but cannot
            # supply any characters that OCR did not see twice here.
            if quantities(val)!=quantities(old):
                return old,'CHECK'
            if not better_supported(old,val,vocabulary):
                return old,'CHECK'
        return val,'AGREED' if quantities(val)==quantities(primary) else 'CHECK'
    return proposal[0],'CHECK'


def better_supported(old,new,vocabulary):
    if len(old)!=len(new) or sum(a!=b for a,b in zip(old,new))!=1:
        return False
    before=old.lower().split()
    after=new.lower().split()
    if len(before)!=len(after):
        return False
    return any(a!=b and re.fullmatch('[а-яё]{5,}',b) and vocabulary[b]>=3
               and vocabulary[a]<=1 for a,b in zip(before,after))


def read_column(crops, primary, tessdata, language, vocabulary=None):
    """Read each cell again, varying both resolution and contrast on disagreement."""
    first=column_read(crops,tessdata,language)
    pending={i:v for i,v in crops.items() if first.get(i)!=primary[i] or suspicious(primary[i])}
    second=column_read(pending,tessdata,language,scale=1.22,threshold=183)
    conflict={i:v for i,v in pending.items() if first.get(i)!=second.get(i) and
              (primary[i] not in (first.get(i),second.get(i)) or suspicious(primary[i]))}
    third=column_read(conflict,tessdata,language,scale=1.55)
    results={}
    for i,crop in crops.items():
        value,state=resolve(primary[i],first.get(i),second.get(i),third.get(i))
        if vocabulary is not None:
            # Rare near-neighbours of frequent words are a retry signal only.
            doubtful=any(len(w)>=5 and vocabulary[w]<=1 and any(
                n>=3 and better_supported(w,v,vocabulary) for v,n in vocabulary.items())
                for w in value.lower().split())
            changed_numbers=quantities(primary[i])!=quantities(value)
            if state=='CHECK' or doubtful or changed_numbers:
                try:
                    value,state=isolated_retry(crop,primary[i],(value,state),tessdata,language,vocabulary)
                except (OSError,ValueError,RuntimeError):
                    state='CHECK'
                if doubtful and value!=primary[i] and not better_supported(
                        first.get(i,'') or '',value,vocabulary):
                    state='CHECK'
        results[i]=value,state
    return results


def split_unit_line(line, tessdata):
    """The slash often touches the last letter of the currency. Only accept
    a split at white space that gives the exact prefix twice and retains the unit."""
    runs=spans((np.asarray(line)<180).any(axis=0))
    candidates=[b for a,b in runs if .48*line.width<b<.83*line.width
                and b-a>=line.height*.60]
    for x in candidates[:2]:
        parts={0:line.crop((0,0,x,line.height)),1:line.crop((x,0,line.width,line.height))}
        first=column_read(parts,tessdata,'rus')
        if first.get(0)!='долларов США/' or not re.fullmatch('[а-яё./ ]+/',first.get(1,'')):
            continue
        if first==column_read(parts,tessdata,'rus',.88):
            return first[0]+first[1]
    return ''


def usd_units(parts, tessdata):
    """Use only the printed bilingual unit. Read physically distinct lines
    in their own languages. The two halves must refer to the same cell."""
    left,right={},{}
    for i,cut in parts.items():
        lines=[(y,b) for y,b in spans((np.asarray(cut)<180).sum(axis=1)>2) if b-y>=13]
        if len(lines)!=2:
            continue
        for dest,(y,b) in zip((left,right),lines):
            dest[i]=cut.crop((0,max(0,y-3),cut.width,min(cut.height,b+3)))
    en=column_read(right,tessdata,'eng')
    en2=column_read(right,tessdata,'eng',1.22,183)
    ru=column_read(left,tessdata,'rus')
    ru2=column_read(left,tessdata,'rus',.88)
    full=column_read(parts,tessdata,'rus+eng')
    full2=column_read(parts,tessdata,'rus+eng',1.22,183)
    result={}
    for i in parts:
        suffix=en.get(i,'')
        prefix=ru.get(i,'')
        if (suffix==en2.get(i) and re.fullmatch(r'USD per [a-zA-Z][a-zA-Z0-9 .-]*',suffix)):
            if prefix!=ru2.get(i) or not re.fullmatch(r'долларов США/[а-яё./ ]+/',prefix):
                # If only the English half can be read, try a word break
                # inside the Russian half. Never reconstruct from translation.
                prefix=split_unit_line(left[i],tessdata)
            if prefix:
                result[i]=prefix+' '+suffix
                continue
        if (full.get(i)==full2.get(i) and re.fullmatch(
                r'долларов США/[а-яё./ ]+/ USD per [a-zA-Z][a-zA-Z0-9 .-]*',full.get(i,''))):
            result[i]=full[i]
    return result


def wrapped_units(parts,tessdata):
    """The currency may start on a separate line, or end the Russian line.
    Read each line in both languages and require both passes to support each
    half of the unit. Do not supply a unit translated from the other half."""
    lines={}
    for i,cut in parts.items():
        boxes=[(a,b) for a,b in spans((np.asarray(cut)<180).sum(axis=1)>2) if b-a>=13]
        if len(boxes) not in (2,3):
            continue
        for j,(a,b) in enumerate(boxes):
            lines[i,j]=cut.crop((0,max(0,a-3),cut.width,min(cut.height,b+3)))
    if not lines:
        return {}
    def read(scale,threshold):
        ru=column_read(lines,tessdata,'rus',scale,threshold)
        en=column_read(lines,tessdata,'eng',scale,threshold)
        results={}
        for i in parts:
            if (i,0) not in lines:
                continue
            j=int((i,2) in lines)
            if j and ru.get((i,0))!='долларов':
                continue
            prefix=('долларов ' if j else '')+ru.get((i,j),'')
            suffix=en.get((i,j+1),'')
            if re.fullmatch(r'per [A-Za-z][A-Za-z0-9 .-]*',suffix):
                # English OCR sees the USD suffix on the same line. Accept
                # only one adjacent token after the last slash in Russian OCR.
                if not re.search(r'/\s*USD$',en.get((i,j),'')):
                    continue
                head,_,tail=prefix.rpartition('/')
                if not tail.strip() or len(tail.strip())>6 or ' ' in tail.strip():
                    continue
                prefix=head+'/'
                suffix='USD '+suffix
            if (re.fullmatch(r'долларов США/[а-яё][а-яё./ ]*/',prefix) and
                    re.fullmatch(r'USD per [a-zA-Z][a-zA-Z0-9 .-]*',suffix)):
                results[i]=re.sub(r'\s+/', '/',prefix)+' '+suffix
        return results
    votes={i:Counter() for i in parts}
    for scale,threshold in [(1,None),(1.22,183),(.88,None)]:
        for i,value in read(scale,threshold).items():
            votes[i][value]+=1
    return {i:v.most_common(1)[0][0] for i,v in votes.items() if len(v)==1 and max(v.values())>=2}


def decimal_dot(cut):
    """Require a compact baseline mark between the major and minor units."""
    ink=np.asarray(cut)<180
    bounds=[]
    for a,b in spans(ink.any(axis=0)):
        crop=ink[:,a:b]
        if b-a>=2 and crop.sum()>=6:
            ys=np.flatnonzero(crop.any(axis=1))
            bounds.append((b-a,ys[0],ys[-1]+1))
    if len(bounds)<4:
        return False
    width,top,base=bounds[-3]
    height=max(b-t for _,t,b in bounds)
    return (base-top<=height*.34 and .4<width/(base-top)<2 and
            base>=max(b for _,_,b in bounds)-height*.18 and
            all(b-t>=height*.6 for _,t,b in bounds[:-3]+bounds[-2:]))


def numeric_debris(rows,cells,xs,start,image,tessdata,hdr,replace):
    """Remove isolated trailing OCR debris only with glyph + OCR agreement.
    Never turn percentages, notes, signs or a different number into a price."""
    from tariff_parser import valid_date
    col=hdr['v']
    crops={}
    for i in range(start,len(rows)):
        raw=rows[i][col]
        if re.fullmatch(r'\d+(?: \d{3})*[.,]\d{2} [а-яА-Яa-zA-Z]',raw):
            cut=view_for(image,xs,cells[i],col)
            if cut and local_edges(image,xs[col:col+2],cells[i]):
                crops[i]=cut
        elif re.fullmatch(r'\d+-\d{2}',raw) and valid_date(rows[i][4])!='UNKNOWN':
            cut=view_for(image,xs,cells[i],col)
            if not cut or not local_edges(image,xs[col:col+2],cells[i]) or not decimal_dot(cut):
                continue
            amount=read_digits(np.asarray(cut),r'\d+\.\d{2}')
            if (amount and raw.split('-')[0]==amount.split('.')[0] and
                    all(column_read({i:cut},tessdata,'eng',m,t).get(i)==amount
                        for m,t in [(1.45,190),(1.55,210)])):
                replace(i,col,amount,'BASELINE_DECIMAL')
    checks=column_read(crops,tessdata,'eng',1.3,180)
    for i,cut in crops.items():
        amount=read_digits(np.asarray(cut),r'\d+\.\d{2}')
        if (amount and canonical_numeric(checks.get(i),'AMOUNT')==amount
                and canonical_numeric(rows[i][col][:-2],'AMOUNT')==amount
                and valid_date(rows[i][4])!='UNKNOWN'):
            replace(i,col,amount,'ISOLATED_AMOUNT')


def read_descriptions(rows,cells,xs,start,image,tessdata,hdr,audit):
    """Apply one text pipeline to both five and six column VVO tables."""
    from tariff_parser import item_id
    from collections import defaultdict
    by_language=defaultdict(dict)
    notes={}
    units={}
    codes={}
    initial={}
    corrections=audit.setdefault('corrections',[])
    labels=audit.setdefault('labels',[])
    five=hdr['width']==5
    bilingual=hdr['currency']=='USD' and hdr['width']==6 and hdr['date']==4
    def replace(i,j,value,basis):
        if value and rows[i][j]!=value:
            corrections.append(dict(row=i+1,column=j+1,original=rows[i][j],value=value,
                                    basis=basis,bbox=cells[i]['cells'][j]['bbox']))
            rows[i][j]=value
    for i in range(start,len(rows)):
        row,c=rows[i],cells[i]
        if len(row)!=len(xs)-1 or (not row[0] and not row[hdr['v']]):
            continue
        data=any(ch.isdigit() for ch in row[hdr['v']]) or (hdr['date'] is not None and bool(re.search(r'\d{4}',row[hdr['date']])))
        limits=local_edges(image,xs[1:3],c)
        if not limits and not data:
            # Numbered subheadings may span every column after the identifier.
            limits=local_edges(image,[xs[1],xs[-1]],c)
        if not limits:
            limits=xs[1:3]
        crop=view_for(image,limits,c,0)
        if not crop or crop.width*crop.height>1_600_000:
            continue
        if five or bilingual:
            cut=view_for(image,xs,c,0)
            if cut:
                code=read_digits(np.asarray(cut),r'\d+(?:\.\d+){1,5}\.?').rstrip('.')
                if code and code!=item_id(row,hdr):
                    codes[i]=(code,cut)
        if data and (five or bilingual):
            cut=view_for(image,xs,c,hdr['u'])
            if cut and local_edges(image,xs[2:4],c):
                units[i]=cut
        initial[i]=row[1]
        lang=language_for(row[1],bilingual)
        prepared,mark=separate_note(crop) if not bilingual else (crop,'')
        by_language[lang][i]=prepared
        if mark:
            notes[i]=mark
    if codes:
        ids=column_read({i:v[1] for i,v in codes.items()},tessdata,'eng',
                        scale=1.55 if bilingual else 2,threshold=180 if bilingual else 170)
        for i,(code,cut) in codes.items():
            prior=rows[i][0]
            other=canonical_numeric(ids.get(i,'').rstrip(','),'ITEM')
            digits=code.replace('.','')
            same_digits=re.sub(r'[^0-9]','',prior)==digits
            if bilingual and (other!=code or any(item_id(r,hdr)==code for r in rows)):
                continue
            if (other==code or same_digits or other.replace('.','')==digits or
                    (not item_id(rows[i],hdr) and not other and any(
                        canonical_numeric(r[0],'ITEM').startswith(code.rsplit('.',1)[0]+'.')
                        for r in rows[max(start,i-3):i+4] if r is not rows[i]))):
                replace(i,0,code,'ISOLATED_IDENTIFIER')
    if bilingual:
        numeric_debris(rows,cells,xs,start,image,tessdata,hdr,replace)
        resolved=usd_units(units,tessdata)
        resolved.update(wrapped_units({i:cut for i,cut in units.items() if i not in resolved},tessdata))
        for i,s in resolved.items():
            replace(i,hdr['u'],s,'BILINGUAL_UNIT')
    elif units:
        readings=read_column(units,{i:rows[i][hdr['u']] for i in units},tessdata,'rus')
        for i,(s,state) in readings.items():
            if state=='AGREED' and re.fullmatch(r'[а-яёА-ЯЁ0-9. /-]{2,60}',s):
                replace(i,hdr['u'],s,'ISOLATED_UNIT')
    vocabulary=Counter(w for label in initial.values() for w in label.lower().split()
                       if re.fullmatch('[а-яё]{5,}',w))
    for lang,parts in by_language.items():
        result=read_column(parts,initial,tessdata,lang,vocabulary)
        for i,(value,state) in result.items():
            marker=notes.get(i,'')
            if value:
                replace(i,1,value,'ISOLATED_LABEL')
            if marker and not rows[i][hdr['v']] and not rows[i][2]:
                replace(i,1,rows[i][1]+' '+marker.translate(SUPERSCRIPT),'SECTION_NOTE')
                marker=''
            labels.append(dict(row=i+1,status=state,language=lang,marker=marker))


SUPERSCRIPT=str.maketrans('0123456789','⁰¹²³⁴⁵⁶⁷⁸⁹')


def bind_references(records, pages):
    """Keep the original reference even when its note cannot be resolved.
    Only associate complete text from uniquely numbered consecutive notes."""
    notes={}
    for p in pages:
        if p.get('method')!='OCR_REVIEW':
            continue
        text=p.get('text','')
        refs=list(re.finditer(r'(?<!\S)([1-9]\d?)\s+[-–—]\s+(?=[А-ЯЁ])',text))
        for m,nxt in zip(refs,refs[1:]):
            if int(nxt[1])!=int(m[1])+1:
                continue
            body=text[m.end():nxt.start()].strip()
            if 10<=len(body)<=750 and body.endswith('.') and not suspicious(body):
                notes.setdefault(m[1],[]).append((p['page'],body))
    by_pos={(r.get('page'),r.get('row')):r for r in records if r.get('extraction_method')=='OCR_GRID'}
    for page in pages:
        audit=page.get('adaptive_read',{})
        applied={m['row'] for m in audit.get('markers',[]) if 'note_page' in m}
        for info in audit.get('labels',[]):
            number=info['marker']
            r=by_pos.get((page['page'],info['row']))
            if not number or not r or info['row'] in applied:
                continue
            message='Сноска '+number
            possible=notes.get(number,[])
            if len(possible)==1 and possible[0][0]>=page['page']:
                where,body=possible[0]
                message+=f' · стр. {where}. {body}'
            r['row_note']=' '.join(filter(None,[r.get('row_note'),message]))
