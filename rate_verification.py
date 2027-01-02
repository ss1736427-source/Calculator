"""Independent numeric-cell verification from immutable scanned PDF originals.

This proves an observed number, not the complete tariff or its applicability.
It never rewrites a candidate, accepts a different price, or uses adjacent rows.
"""
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

from row_evidence import checksum, row_hash

VERSION = 1
FIELDS = ('rate_check', 'rate_observed', 'rate_item_check')
AMOUNT = r'[0-9]{1,8}\.[0-9]{2}'


def result(state='UNVERIFIED', value='', item=False):
    return dict(rate_check=state, rate_observed=value,
                rate_item_check='MATCH' if item else '')


def configuration():
    from ocr_support import locate_tessdata, embedded_ready
    from extraction_cache import fingerprint
    data = locate_tessdata(None)
    if not data or not embedded_ready(data):
        return None
    signature = fingerprint(True, data)
    if not signature:
        return None
    return data, checksum([signature, hashlib.sha256(Path(__file__).read_bytes()).hexdigest()])


def header_column(entry):
    from scan_table import scanned_header, vvo_header
    indices = set()
    for key in ('raw_header', 'isolated_header'):
        row = entry.get(key)
        if not isinstance(row, list):
            continue
        off = entry.get('recognized_header_row')
        ordinal = None
        if isinstance(off, int) and 0 <= off < len(entry['rows']):
            ordinal = [c['text'] for c in entry['rows'][off]['cells']]
        hdr = scanned_header(row) or vvo_header(row, ordinal)
        if hdr and hdr['n'] == 1:
            indices.add(hdr['v'])
    return next(iter(indices)) if len(indices) == 1 else None


def same_box(a, b):
    try:
        if isinstance(a, str):
            a = json.loads(a)
        return len(a) == len(b) == 4 and all(abs(float(x)-float(y)) <= .02 for x,y in zip(a,b))
    except (ValueError, TypeError, AttributeError):
        return False


def read_amount(clean, original, tessdata):
    """Separate template recognition and optical OCR of both views.

    The grid-cleaned view is not allowed to prove a number alone; an
    unmodified interior image must independently yield the exact amount.
    """
    import numpy as np
    from scan_digits import read_at_threshold, canonical_numeric
    from scan_labels import numeric_crop, decimal_dot, optical_read
    c = numeric_crop(clean)
    raw = numeric_crop(original)
    if c is None or raw is None:
        return ''
    ts = (165, 170, 180, 190, 195, 200)
    glyphs = [read_at_threshold(np.asarray(c), t) for t in ts]
    valid = {v for v in glyphs if re.fullmatch(AMOUNT, v)}
    if len(valid) != 1:
        return ''
    value = next(iter(valid))
    if glyphs.count(value) < 4:
        # A faded cell may become readable at higher ink thresholds. Do not
        # retry a conflicting glyph or lower the minimum count.
        extra=[read_at_threshold(np.asarray(c), t) for t in (210,215)]
        if set(v for v in extra if re.fullmatch(AMOUNT,v))-{value}:
            return ''
        glyphs+=extra
    if glyphs.count(value) < 4 or sum(decimal_dot(c,t) for t in ts+(210,215)) < 3:
        return ''
    # Reject a visible leading horizontal sign, even if OCR suppresses it.
    from scan_labels import spans
    for view in (raw,c):
        ink = np.asarray(view) < 175
        chunks = spans(ink.any(axis=0))
        if chunks:
            a,b = chunks[0]
            ys = np.flatnonzero(ink[:,a:b].any(axis=1))
            if len(ys) and b-a >= 5 and b-a > 1.8*(ys[-1]-ys[0]+1):
                return ''
    readings = [[optical_read(view,tessdata,'eng',s,t) for s,t in
                 ((1.2,None),(2,None),(1.7,195))] for view in (c,raw)]
    all_values = [canonical_numeric(v,'AMOUNT') for vs in readings for v in vs]
    if any(re.search(r'[-−–+%=/]',v) for vs in readings for v in vs):
        return ''
    if set(all_values)-{''} != {value} or any(
            value not in [canonical_numeric(v,'AMOUNT') for v in vs] for vs in readings):
        return ''
    return value


def read_item(clean, original, tessdata, expected):
    """Confirm the OCR item using printed glyphs in both physical views.

    OCR at page scale already supplied the candidate. A second glyph method
    is more reliable for dotted identifiers than language-based word OCR.
    """
    import numpy as np
    from scan_labels import numeric_crop
    from scan_digits import read_at_threshold, canonical_numeric
    for view in (clean, original):
        v=numeric_crop(view)
        if v is None:
            return False
        reads=[canonical_numeric(read_at_threshold(np.asarray(v),t),'ITEM')
               for t in (165,170,180,190,195,200)]
        if reads.count(expected)<4 or set(reads)-{''}!={expected}:
            return False
    return True


def check_page(page, entry, rows, tessdata):
    import pymupdf
    from PIL import Image
    from scan_table import DPI, PIXEL_LIMIT, deskew, grid, pdf_box, bounded_row_columns
    from scan_labels import local_edges
    from scan_digits import canonical_numeric
    values = {}
    col = header_column(entry)
    if (col is None or entry.get('dpi') != DPI or
            page.rect.width*page.rect.height*(DPI/72)**2 > PIXEL_LIMIT):
        return values
    pix=page.get_pixmap(dpi=DPI,colorspace=pymupdf.csGRAY,alpha=False)
    original,angle=deskew(Image.frombytes('L',(pix.width,pix.height),pix.samples))
    clean,xs,ys,hr,vr=grid(original)
    if (xs != entry.get('grid_columns') or abs(angle-entry.get('rotation_degrees',99))>.001
            or not (0 < col < len(xs)-1)):
        return values
    def crop(image,c,j,local=False):
        l,r=xs[j:j+2]
        if local:
            edges=local_edges(original,[l,r],c)
            if edges and max(abs(a-b) for a,b in zip(edges,(l,r)))>3:
                l,r=edges
        top,bottom=c['y0'],c['y1']
        inset=8 if local and min(r-l,bottom-top)>30 else 5
        # A second view can omit more border pixels only if the cleaned
        # image shows no printed ink in the additional removed strip.
        if inset==8:
            import numpy as np
            a=np.asarray(clean.crop((l+5,top+5,r-5,bottom-5)))
            if min(a.shape)<7 or (a[:3]<170).any() or (a[-3:]<170).any() or (a[:,:3]<170).any() or (a[:,-3:]<170).any():
                inset=5
        return image.crop((l+inset,top+inset,r-inset,bottom-inset))
    for row in rows:
        k=row_hash(row)
        values[k]=result('UNREADABLE')
        try:
            index=int(row['row'])-1
            if not 0 <= index < len(entry['rows']):
                continue
            c=entry['rows'][index]; y0,y1=c['y0'],c['y1']
            if y0 not in ys or y1 not in ys or ys.index(y1)!=ys.index(y0)+1:
                continue
            if not bounded_row_columns(c,xs,vr,(0,col)):
                continue
            # A global row line may cross only adjacent columns (merged
            # price cells); both horizontal rules must cross this rate cell.
            if not all(hr[max(0,y-6):y+7,xs[col]+8:xs[col+1]-8].any(axis=0).mean()>=.75
                       for y in (y0,y1)):
                continue
            # Prove the original row and rate column, not just any box containing a number.
            rate_box=pdf_box([xs[col],y0,xs[col+1],y1],angle,pix.width,pix.height,page.rect)
            row_box=pdf_box([xs[0],y0,xs[-1],y1],angle,pix.width,pix.height,page.rect)
            if not (same_box(row['rate_bbox'],rate_box) and same_box(row['row_bbox'],row_box)
                    and same_box(c['cells'][col]['bbox'],rate_box)):
                continue
            amount=read_amount(crop(clean,c,col),crop(original,c,col,True),tessdata)
            if not amount:
                continue
            raw=canonical_numeric(row.get('rate_raw'),'AMOUNT')
            from decimal import Decimal
            if raw!=amount or (row.get('rate') and Decimal(str(row['rate']))!=Decimal(amount)):
                values[k]=result('CONFLICT',amount)
                continue
            item=read_item(crop(clean,c,0),crop(original,c,0,True),tessdata,row['item']) if row['airport']=='VVO' and row['page']=='1' else False
            values[k]=result('MATCH',amount,item)
        except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError,ArithmeticError):
            continue
    return values


def verify_document(folder, digest, evidence, rows, hashes, config):
    """Cache only results bound to exact row manifest, original and reader build."""
    if not config or not rows:
        return {}
    data,signature=config
    path=folder/(digest+'.pdf')
    try:
        body=path.read_bytes()
        if hashlib.sha256(body).hexdigest()!=digest:
            return {}
        key=checksum([VERSION,signature,digest,evidence['row_manifest']['checksum'],
                      sorted(row_hash(r) for r in rows)])
        cache=folder/(digest+'.rate-check.json')
        values={}
        try:
            saved=json.loads(cache.read_text(encoding='utf-8'))
            if saved['key']==key and saved['checksum']==checksum(saved['results']):
                # Reuse only matches. Reattempt unresolved/conflicting rows
                # on the next run, not the entire OCR of a known document.
                values={h:v for h,v in saved['results'].items() if v['rate_check']=='MATCH' and h in hashes}
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            pass
        import pymupdf
        by_page=defaultdict(list)
        for r in rows:
            if row_hash(r) in hashes and row_hash(r) not in values:
                by_page[str(r['page'])].append(r)
        with pymupdf.open(stream=body,filetype='pdf') as doc:
            for entry in evidence['pages']:
                p=entry.get('page')
                if entry.get('method')=='OCR_REVIEW' and isinstance(p,int) and 0<p<=len(doc) and by_page.get(str(p)):
                    values.update(check_page(doc[p-1],entry,by_page[str(p)],data))
        if not values:
            return {}
        payload={'key':key,'manifest':evidence['row_manifest']['checksum'],'signature':signature,'results':values,'checksum':checksum(values)}
        try:
            temp=cache.with_suffix('.tmp')
            temp.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
            temp.replace(cache)
        except OSError:
            pass
        return values
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError):
        return {}
