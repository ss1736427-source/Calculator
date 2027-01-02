"""Coordinate-based extraction of ruled scanned tariff tables.

Original documents are never altered. OCR candidates always require review.
"""
import csv
import io
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image
from PIL import ImageOps
import pymupdf

from ocr_support import embedded_tessdata_path

DPI = 250
PIXEL_LIMIT = 18_000_000


def locate_tesseract():
    paths = [shutil.which("tesseract"), str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tesseract-OCR/tesseract.exe")]
    return next((p for p in paths if p and Path(p).is_file()), None)


def deskew(img):
    """Estimate small rotation by horizontal line projection on a preview."""
    preview = img.copy()
    preview.thumbnail((1000, 1000))
    def score(angle):
        a = np.asarray(preview.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255))
        # Robust to merged cells: a sharply aligned rule crosses much of the page.
        p = (a < 195).mean(axis=1)
        return float(np.sum(np.maximum(p - .30, 0) ** 2))
    candidates = [i / 10 for i in range(-18, 19, 2)]
    best = max(candidates, key=score)
    best = max([best + i / 20 for i in range(-2, 3)], key=score)
    if score(best) <= score(0) * 1.03:
        best = 0.
    return img.rotate(best, resample=Image.Resampling.BILINEAR, fillcolor=255), best


def _runs(ink, width, fraction):
    """Mask horizontal long, mostly continuous dark runs, allowing faint gaps."""
    cs = np.cumsum(ink, axis=1, dtype=np.int32)
    cs = np.pad(cs, ((0, 0), (1, 0)))
    hits = cs[:, width:] - cs[:, :-width] >= width * fraction
    starts = np.pad(hits, ((0, 0), (width // 2, width - 1 - width // 2)))
    # Expand across the window, then ±1 pixel vertically.
    for shift in (1, 2, 4, 8, 16, 32):
        starts[:, shift:] |= starts[:, :-shift].copy()
        starts[:, :-shift] |= starts[:, shift:].copy()
    starts[1:, :] |= starts[:-1, :].copy()
    starts[:-1, :] |= starts[1:, :].copy()
    return starts


def _positions(mask, threshold, max_group=8):
    scores = mask.mean(axis=1)
    ids = np.flatnonzero(scores >= threshold)
    groups = np.split(ids, np.flatnonzero(np.diff(ids) > 3) + 1)
    return [int(round(np.average(g, weights=scores[g]))) for g in groups if 0 < len(g) <= max_group]


def grid(img):
    a = np.asarray(img)
    ink = a < 195
    h = _runs(ink, 72, .82)
    v = _runs(ink.T, 72, .82).T
    # Vertical rules are allowed to be broken at merged group headings.
    xs = _positions(v.T, .12, 35)
    ys = _positions(h, .40)
    # OCR on contrast-enhanced raster without long table rules.
    cleaned = np.clip((a.astype(np.int16) - 100) * 1.65, 0, 255).astype(np.uint8)
    cleaned[h | v] = 255
    return Image.fromarray(cleaned), xs, ys, h, v


def read_words_external(img, tessdata, exe):
    b = io.BytesIO()
    img.save(b, format="PNG")
    env = dict(os.environ, OMP_THREAD_LIMIT="1")
    res = subprocess.run([exe, "stdin", "stdout", "--tessdata-dir", tessdata,
                          "-l", "rus+eng", "--psm", "11", "--dpi", str(DPI), "-c", "tessedit_create_tsv=1"],
                         input=b.getvalue(), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, timeout=100, check=True, env=env,
                         **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
    words = []
    for r in csv.DictReader(io.StringIO(res.stdout.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE):
        if r.get("level") != "5" or not (r.get("text") or "").strip() or None in r:
            continue
        x, y, w, h = (int(r[k]) for k in ("left", "top", "width", "height"))
        words.append({"text": r["text"], "box": [x, y, x + w, y + h],
                      "confidence": float(r["conf"]), "backend": "TESSERACT_CLI"})
    return words


def read_words_embedded(img, tessdata, language="rus+eng"):
    """Use MuPDF's compiled-in Tesseract, not a separately installed executable.
    RGB is required; the OCR PDF text boxes do not expose confidence values.
    """
    rgb=img.convert("RGB")
    pix=pymupdf.Pixmap(pymupdf.csRGB,rgb.width,rgb.height,rgb.tobytes(),False)
    pix.set_dpi(DPI,DPI)
    try:
        data=pix.pdfocr_tobytes(language=language,tessdata=embedded_tessdata_path(tessdata))
    except pymupdf.mupdf.FzErrorBase as exc:
        raise RuntimeError(str(exc)) from exc
    with pymupdf.open("pdf",data) as doc:
        page=doc[0];sx=rgb.width/page.rect.width;sy=rgb.height/page.rect.height
        return [{"text":v[4],"box":[v[0]*sx,v[1]*sy,v[2]*sx,v[3]*sy],
                 "confidence":None,"backend":"PYMUPDF_TESSERACT"} for v in page.get_text("words") if v[4].strip()]


def read_words(img,tessdata):
    exe=locate_tesseract()
    if exe:
        try:return read_words_external(img,tessdata,exe)
        except (OSError,subprocess.SubprocessError,UnicodeError,ValueError):
            # A broken external installation cannot disable the bundled OCR.
            pass
    return read_words_embedded(img,tessdata)


def text_of(words):
    """Order within a cell, grouping words on the same baseline."""
    lines = []
    for w in sorted(words, key=lambda w: ((w["box"][1] + w["box"][3]) / 2, w["box"][0])):
        x0, y0, x1, y1 = w["box"]
        cy = (y0 + y1) / 2
        if not lines or abs(cy - lines[-1][0]) > max(5, (y1-y0)*.55):
            lines.append([cy, [w]])
        else:
            lines[-1][1].append(w)
    return " ".join(" ".join(w["text"] for w in sorted(line, key=lambda w:w["box"][0])) for _, line in lines)


def cell_words(words, x0, y0, x1, y1):
    return [w for w in words if x0 <= (w["box"][0] + w["box"][2]) / 2 < x1
            and y0 <= (w["box"][1] + w["box"][3]) / 2 < y1]


def pdf_box(box, angle, width, height, rect):
    """Map the deskewed raster rectangle back to an original PDF-point bounding box."""
    a = math.radians(angle)
    points = []
    for x in (box[0], box[2]):
        for y in (box[1], box[3]):
            dx, dy = x-width/2, y-height/2
            xx = math.cos(a)*dx - math.sin(a)*dy + width/2
            yy = math.sin(a)*dx + math.cos(a)*dy + height/2
            points.append((rect.x0+xx*rect.width/width,rect.y0+yy*rect.height/height))
    return [round(max(rect.x0,min(x for x,y in points)),2),
            round(max(rect.y0,min(y for x,y in points)),2),
            round(min(rect.x1,max(x for x,y in points)),2),
            round(min(rect.y1,max(y for x,y in points)),2)]


def raster_page(page, tessdata, keep_image=False):
    if page.rect.width*page.rect.height*(DPI/72)**2 > PIXEL_LIMIT:
        raise ValueError("Page exceeds OCR pixel limit")
    p = page.get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY, alpha=False)
    img, angle = deskew(Image.frombytes("L", (p.width, p.height), p.samples))
    clean, xs, ys, hr, vr = grid(img)
    words = read_words(clean, tessdata)
    raster = (words, xs, ys, hr, vr, angle, p.width, p.height)
    return (*raster, clean, img) if keep_image else raster


def reconstruct(words, xs, ys, hr, angle, width, height, rect):
    """Return grid cells and per-row evidence; do not infer missing boundaries."""
    if not (4 <= len(xs) <= 15 and len(ys) >= 3):
        return [], []
    if min(np.diff(xs)) < 22 or xs[-1] - xs[0] < width * .50:
        return [], []
    rows, cells = [], []
    for y0, y1 in zip(ys, ys[1:]):
        if y1-y0 < 12:
            continue
        row, ce = [], []
        for x0, x1 in zip(xs, xs[1:]):
            ws = cell_words(words, x0, y0, x1, y1)
            row.append(text_of(ws))
            ce.append({"text": row[-1], "bbox": pdf_box([x0,y0,x1,y1],angle,width,height,rect),
                       "min_confidence": (round(min(w["confidence"] for w in ws),2) if ws and all(w["confidence"] is not None for w in ws) else None)})
        rows.append(row)
        cells.append({"y0": y0, "y1": y1,
                      "bbox": pdf_box([xs[0],y0,xs[-1],y1],angle,width,height,rect), "cells": ce})
    return rows, cells


def attach_merged_notes(rows, cells, note_col, words, xs, hr, angle, width, height, rect):
    """Copy the note ONLY to rows sharing an explicitly bounded note cell."""
    if note_col is None or not rows:
        return
    x0, x1 = xs[note_col:note_col+2]
    inset = max(4, int((x1-x0)*.05))
    def is_rule(y):
        band = hr[max(0,y-6):min(height,y+7),x0+inset:x1-inset]
        return bool(band.size and band.any(axis=0).mean() > .55)
    boundaries = [cells[0]["y0"]] + [row["y1"] for row in cells]
    edges = [i for i,y in enumerate(boundaries) if is_rule(y)]
    for start, stop in zip(edges, edges[1:]):
        if stop-start < 2:
            continue
        y0,y1 = boundaries[start],boundaries[stop]
        ws = cell_words(words, x0, y0, x1, y1)
        note = text_of(ws)
        if not note:
            continue
        box = pdf_box([x0,y0,x1,y1],angle,width,height,rect)
        for i in range(start,stop):
            # Keep original unmerged OCR cell in the evidence and attach shared text separately.
            rows[i][note_col]=note
            cells[i]["merged_note_bbox"]=box
            cells[i]["merged_note_text"]=note


def scanned_header(row):
    from tariff_parser import header

    recognized = header(row)
    if recognized or len(row) != 6:
        return recognized
    # A ruled table can still have a clear «измерения» when OCR mangles
    # «Единица». Keep the original cells in evidence and check every other
    # identifying heading before retrying the usual header parser.
    number=bool(re.fullmatch(r'(?:№|no\.?|n[º°])\s*[пn]\s*/\s*[пn]',row[0].strip(),re.I))
    if not (('№' in row[0] or number) and 'наименование' in row[1].casefold()
            and 'измерения' in row[2].casefold() and 'стоимость' in row[3].casefold()
            and 'действия' in row[4].casefold() and 'примечания' in row[5].casefold()):
        return None
    normalized = row.copy()
    if number:normalized[0]='№ п/п'
    normalized[2] = 'Единица измерения'
    return header(normalized)


def vvo_header(row, ordinal=None):
    """Recognize the two documented VVO layouts from independent column cues.

    This is structural recognition, not OCR correction. Unknown VAT/currency
    stays unknown; the original header is retained in the page evidence.
    """
    from tariff_parser import currency

    low = [r.casefold() for r in row]
    if len(low) not in (5, 6):
        return None
    if not ('№' in low[0] or re.search(r'\b(?:no|ne)\b', low[0])):
        return None
    if 'наименование' not in low[1]:
        return None
    unit = 'измерен' in low[2] or 'единиц' in low[2] or '/unit' in low[2]
    if not unit:
        return None
    if len(low) == 6:
        # Bilingual foreign-operator form. Require independent price, date,
        # notes and currency cues, not just six columns or a previous page.
        rate, date, note = low[3:]
        if not ('service' in low[1] and 'designation' in low[1]
                and 'стоимость' in rate and currency(rate) == 'USD'
                and ('действия' in date or re.search(r'ef[ft]ective\s+date', date))
                and ('примечан' in note or 'remarks' in note)):
            return None
        vat = 'EXCLUDED' if re.search(r'без\s+ндс|[vу]at\s+not\s+included', rate) else 'UNKNOWN'
        return dict(n=1,u=2,v=3,vat=vat,currency='USD',cur=None,date=4,
                    note=5,conditions=None,width=6)
    # Five-column non-operator price list. The independently observed column
    # numbers must also agree (allow one unreadable OCR ordinal).
    if ('наименование услуг' not in low[1] or ordinal is None or len(ordinal)!=5
            or sum(v.strip()==str(i) for i,v in enumerate(ordinal,1))<4):
        return None
    date, rate = low[3:]
    if not re.search(r'де[йи]стви',date) or not ('руб' in rate or 'ндс' in rate):
        return None
    vat = ('INCLUDED' if 'включая' in rate and 'ндс' in rate and 'без' not in rate
           else 'UNKNOWN')
    return dict(n=1,u=2,v=4,vat=vat,currency=currency(rate),cur=None,date=3,
                note=None,conditions=None,width=5)


def bilingual_header(row, cell, xs, image, tessdata):
    """Read the date and unit headings from this page only. Reject conflicts."""
    from scan_labels import column_read, view_for
    from tariff_parser import currency
    if (len(row)!=6 or 'service' not in row[1].lower() or 'наименован' not in row[1].lower()
            or currency(row[3])!='USD' or 'стоимость' not in row[3].lower()):
        return None
    if re.search(r'включая\s+ндс|с\s+ндс|vat\s+included',row[3],re.I):
        return None
    titles=row.copy()
    if 'действия' not in row[4].lower() or 'измерен' not in row[2].lower():
        cuts={j:view_for(image,xs,cell,j) for j in (2,4)}
        if not all(cuts.values()):
            return None
        first=column_read(cuts,tessdata,'rus')
        other=column_read(cuts,tessdata,'rus+eng',1.22,183)
        reads=[first,other]
        for j,cue in [(2,'единица измерения'),(4,'дата начала действия')]:
            if cue in row[j].lower():
                continue
            hits=[r[j] for r in reads if cue in r.get(j,'').lower()]
            if len(hits)<2 and len(reads)==2:
                retry=column_read(cuts,tessdata,'rus',1.3,210)
                reads.append(retry)
                if cue in retry.get(j,'').lower():
                    hits.append(retry[j])
            if len(hits)<2:
                return None
            titles[j]=hits[0]
    hdr=vvo_header(titles)
    return (hdr,titles) if hdr and hdr['vat']=='EXCLUDED' else None


def vvo_recover_header(rows, words, xs, ys):
    """Find a VVO heading inside the grid, or in the band above its first rule.

    Require each header's own semantic markers; never inherit a schema onto
    a footer or unrelated appendix. Keep original row indices and bounds.
    """
    for i, row in enumerate(rows[:5]):
        hdr = vvo_header(row, rows[i+1] if i+1<len(rows) else None)
        if hdr:
            return i, hdr, row, 'GRID_HEADER_CUES', None
    if len(xs)!=7 or len(rows)<2 or not ys:
        return None
    # At 250 DPI the observed continuation heading is about 180 px high.
    # Bounded by approximately one inch, not arbitrary title/body OCR.
    for depth in (180, DPI):
        top = max(0,ys[0]-depth)
        row = [text_of(cell_words(words,a,top,b,ys[0])) for a,b in zip(xs,xs[1:])]
        hdr = vvo_header(row)
        if hdr:
            return -1, hdr, row, 'ABOVE_FIRST_RULE', [xs[0],top,xs[-1],ys[0]]
    return None


def reread_vvo_airport_table(image, rows, cells, xs, first, tessdata):
    """Use separated numeric and text cells for the airport's six-column form."""
    from scan_digits import read_numeric_cell
    from tariff_parser import header

    def bounds(index, col):
        return xs[col], cells[index]['y0'], xs[col+1], cells[index]['y1']

    def text_cell(index, col):
        x0, y0, x1, y1 = bounds(index, col)
        crop = image.crop((x0+7, y0+5, x1-7, y1-5))
        return text_of(read_words(ImageOps.expand(crop, border=18, fill=255), tessdata))

    header_cells = [text_cell(first, j) for j in range(6)]
    parsed = header(header_cells)
    if not parsed or (parsed['n'], parsed['u'], parsed['v'], parsed['date'], parsed['note'], parsed['currency']) != (1, 2, 3, 4, 5, 'RUB'):
        return None

    corrected = [row.copy() for row in rows]
    uncertain = []
    corrected[first] = header_cells
    for i in range(first+1, len(rows)):
        code = read_numeric_cell(image, *bounds(i, 0), r'\d+(?:\.\d+){1,4}\.?')
        corrected[i][0] = code
        amount_pattern = r'\d{1,8}\.\d{2}'
        date_pattern = r'\d{2}\.\d{2}\.\d{4}'
        amount_digits = read_numeric_cell(image, *bounds(i, 3), amount_pattern, thresholds=(175, 190, 205))
        if not code:
            if amount_digits or any(ch.isdigit() for ch in rows[i][3]):
                uncertain.append({'row':i+1, 'reason':'OCR_ITEM_UNREADABLE', 'cells':rows[i]})
            continue
        corrected[i][1] = text_cell(i, 1)
        if not amount_digits and not rows[i][3]:
            continue
        corrected[i][2] = text_cell(i, 2)
        amount = text_cell(i, 3)
        date = text_cell(i, 4)
        date_digits = read_numeric_cell(image, *bounds(i, 4), date_pattern, thresholds=(175, 190, 205)) if date else ''
        # A numeric value needs agreement with a separate glyph read. No
        # amount or effective date is inferred from adjacent rows.
        for col, value, digit_read in ((3, amount, amount_digits), (4, date, date_digits)):
            compact = value.replace(' ', '')
            corrected[i][col] = compact if compact and compact == digit_read else ''
        if not corrected[i][3] or not corrected[i][4]:
            uncertain.append({'row':i+1, 'reason':'OCR_NUMERIC_CELL_UNCERTAIN', 'cells':rows[i]})
        cells[i]['isolated_ocr'] = {
            'item': code, 'label': corrected[i][1], 'unit': corrected[i][2],
            'rate': amount, 'date': date, 'rate_agreed': bool(corrected[i][3]), 'date_agreed': bool(corrected[i][4]),
        }
    return corrected, parsed, uncertain


def bounded_row_columns(cell,xs,vr,columns):
    """Check that the column dividers physically cross this data row."""
    y0,y1=cell["y0"]+8,cell["y1"]-8
    edges={xs[j] for col in columns for j in (col,col+1)}
    return y1>y0 and all((band:=vr[y0:y1,max(0,x-8):x+9]).size
                         and band.any(axis=1).mean()>=.5 for x in edges)


def recover_scan_numbers(out, rejected, rows, cells, xs, vr, hdr, contexts, meta,
                         page_no, table_bbox, images, tessdata, backend, section_ids=()):
    """Second pass only on missed IDs and unparsed prices, not on good rows.

    Primary candidates, row numbering, section hierarchy and proof IDs stay
    unchanged. Original words/cells remain in the page evidence.
    """
    from decimal import Decimal
    from scan_digits import isolated_numeric_agreement
    from tariff_parser import row_candidates, decimal, item_id
    if hdr['n']!=1:
        return []
    clean,original=images
    by_row={r['row']:r for r in out}
    existing={r['item'] for r in out}|set(section_ids)
    attempts=[]
    def numeric(index,col,kind):
        cell=cells[index]
        return isolated_numeric_agreement(clean,original,
            (xs[col],cell['y0'],xs[col+1],cell['y1']),kind,tessdata)
    def unsafe_price(raw):
        # Do not reinterpret a visible formula, negative sign, percent, or
        # substantial text as a standalone amount.
        return bool(re.search(r'[%+*/=]|(?:^|\s)[-−]\s*\d|[а-яa-zё]{3,}',raw,re.I))
    def price_attempt(index,raw):
        result=numeric(index,hdr['v'],'AMOUNT')
        prior=decimal(raw)
        if result['value'] and prior is not None and Decimal(result['value'])!=Decimal(prior):
            result.update(value='',status='PRIMARY_PRICE_CONFLICT')
        return result
    def mark(rec,amount):
        # Agreement means only a stronger candidate for human review.
        rec.update(rate='',rate_raw=amount,rate_kind='OCR_UNCERTAIN',
                   ocr_review='ISOLATED_NUMERIC_AGREEMENT_REVIEW',
                   ocr_rate_confidence=None,extraction_method='OCR_GRID',
                   status='REVIEW',calculable=False,ocr_backend=backend)
    recovered=set()
    # Resolve independently proven missed item numbers with numeric price.
    for failure in rejected:
        if failure['reason']!='OCR_ITEM_UNREADABLE_OR_MERGED':
            continue
        i=failure['row']-1
        r=rows[i]
        raw=r[hdr['v']]
        if (i not in contexts or i+1 in by_row or item_id(r,hdr)
                or not r[hdr['n']] or not r[hdr['u']]
                or not any(c.isdigit() for c in raw) or unsafe_price(raw)
                or not bounded_row_columns(cells[i],xs,vr,(0,hdr['u'],hdr['v']))):
            continue
        audit={'row':i+1,'original_item':r[0],'original_rate':raw,
               'item_bbox':cells[i]['cells'][0]['bbox'],
               'rate_bbox':cells[i]['cells'][hdr['v']]['bbox'],
               'item_read':numeric(i,0,'ITEM'),'outcome':'UNRESOLVED'}
        attempts.append(audit)
        code=audit['item_read']['value']
        if not code:
            continue
        if code in existing:
            audit['outcome']='DUPLICATE_ITEM'
            continue
        audit['price_read']=price_attempt(i,raw)
        amount=audit['price_read']['value']
        if not amount:
            continue
        corrected=r.copy()
        corrected[0],corrected[hdr['v']]=code,amount
        rr=row_candidates([corrected],hdr,dict(contexts[i]),meta,page_no,table_bbox,i)
        if not rr:
            continue
        rec=rr[0]
        mark(rec,amount)
        rec.update(row_bbox=cells[i]['bbox'],rate_bbox=cells[i]['cells'][hdr['v']]['bbox'])
        if 'merged_note_bbox' in cells[i]:
            rec['note_bbox']=cells[i]['merged_note_bbox']
        out.append(rec)
        existing.add(code)
        recovered.add(i+1)
        audit['outcome']='ITEM_AND_PRICE_RECOVERED'
    # Existing rows: improve only a missing or unparseable price, never a
    # numeric value (including the five user-reviewed test rates).
    for i,rec in sorted(by_row.items()):
        if rec['rate_kind'] not in ('MISSING','FORMULA_OR_TEXT'):
            continue
        raw=rows[i-1][hdr['v']]
        if unsafe_price(raw) or (raw and not any(c.isdigit() for c in raw)):
            continue
        if not bounded_row_columns(cells[i-1],xs,vr,(hdr['u'],hdr['v'])):
            continue
        audit={'row':i,'original_item':rec['item'],'original_rate':raw,
               'rate_bbox':cells[i-1]['cells'][hdr['v']]['bbox'],
               'price_read':price_attempt(i-1,raw),'outcome':'UNRESOLVED'}
        attempts.append(audit)
        amount=audit['price_read']['value']
        if amount:
            mark(rec,amount)
            audit['outcome']='PRICE_RECOVERED'
    if recovered:
        rejected[:]=[r for r in rejected if r['row'] not in recovered]
        out.sort(key=lambda r:r['row'])
    return attempts


def trailing_row(words, xs, ys, image):
    """Five-column scans may end at six aligned rule tips. Require visible
    borders AND a single printed number, unit, date and price below the last rule."""
    if len(xs)!=6 or len(ys)<3 or image.height-ys[-1]<44:
        return None
    y=ys[-1]
    a=np.asarray(image)
    ends=[]
    for x in xs:
        band=a[y+6:y+365,max(0,x-10):x+11]
        ink=np.any(band<175,axis=1)
        gaps=np.flatnonzero(np.convolve((~ink).astype(int),[1]*6,'valid')==6)
        end=int(gaps[0]) if len(gaps) else len(ink)
        if end<38 or end>=359 or ink[:end].mean()<.91:
            return None
        ends.append(y+6+end)
    if max(ends)-min(ends)>10:
        return None
    b=int(np.median(ends))
    fields=[text_of(cell_words(words,l,y,r,b)) for l,r in zip(xs,xs[1:])]
    if (re.fullmatch(r'\d+(?:\.\d+){1,5}\.?',fields[0]) and fields[1] and fields[2]
            and re.fullmatch(r'\d{2}\.\d{2}\.\d{4}',fields[3])
            and re.fullmatch(r'\d+(?: \d{3})*[.,]\d{2}',fields[4])):
        return b
    return None


def extract_scan(page, meta, page_no, tessdata, active=None):
    """OCR one scanned PDF page; never authorizes or silently repairs a rate."""
    from tariff_parser import row_candidates, item_id
    separate=meta.get('airport')=='VVO'
    words,xs,ys,hr,vr,angle,w,h,*image=raster_page(page,tessdata,keep_image=True) if separate else raster_page(page,tessdata)
    tail=trailing_row(words,xs,ys,image[1]) if separate and len(image)==2 else None
    if tail:
        ys=[*ys,tail]
    rows,cells=reconstruct(words,xs,ys,hr,angle,w,h,page.rect)
    entry={"page":page_no,"method":"OCR_REVIEW","text":text_of(words),
           "rotation_degrees":angle,"dpi":DPI,"ocr_backend":next((word.get("backend") for word in words if word.get("backend")),"UNKNOWN"),
           "words":[{**word,"bbox":pdf_box(word["box"],angle,w,h,page.rect)} for word in words],
           "grid_columns":xs,"grid_rows":ys,"rows":cells}
    if tail:
        entry['last_row_boundary']='ALIGNED_VERTICAL_ENDS'
    # Repeated headings are normal; require a recognized tariff header on each scan.
    found=next(((i,hdr) for i,r in enumerate(rows[:5]) if (hdr:=scanned_header(r))),None)
    recovered = None
    if found is None and meta.get('airport')=='VVO':
        recovered = vvo_recover_header(rows, words, xs, ys)
        if recovered:
            found = recovered[:2]
    if len(image)==2 and len(xs)==7 and (not found or found[1]['date'] is None or found[1]['currency']=='UNKNOWN'):
        from adaptive_scan import reread_header
        index=found[0] if found else 0
        if rows and index>=0 and 'наименован' in rows[index][1].lower():
            try:
                second=reread_header(image[1],cells,xs,index,tessdata)
                if not second and found and found[1]['date'] is None:
                    # Re-read the date header in isolation. Keep the rest of the
                    # independently recognized heading, including its VAT basis.
                    cut=image[1].crop((xs[4]+12,cells[index]['y0']+5,xs[5]-12,cells[index]['y1']-5))
                    if min(cut.size)>=10 and cut.width*cut.height<250000:
                        headings=[text_of(read_words_embedded(ImageOps.expand(
                            cut.resize((cut.width*m,cut.height*m)),border=24,fill=255),tessdata)) for m in (1,2)]
                        if all(h.casefold()=='дата начала действия' for h in headings):
                            titles=rows[index].copy()
                            titles[4]=headings[0]
                            retry_header=scanned_header(titles)
                            if retry_header and retry_header["date"]==4:
                                second=retry_header,titles
                if second and (not found or (found[1]['currency'] in ('UNKNOWN',second[0]['currency'])
                        and found[1]['vat'] in ('UNKNOWN',second[0]['vat']))):
                    found=(index,second[0])
                    entry['isolated_header']=second[1]
            except (OSError,ValueError,TypeError,RuntimeError) as exc:
                entry['header_retry_error']=str(exc)
    if len(image)==2 and len(xs)==7 and rows and (not found or
            (found[0]>=0 and found[1]['currency']=='USD' and
             (found[1]['vat']=='UNKNOWN' or found[1]['date'] is None))):
        index=found[0] if found else 0
        try:
            candidate=bilingual_header(rows[index],cells[index],xs,image[1],tessdata)
            if candidate:
                found=(index,candidate[0])
                entry['isolated_header']=candidate[1]
        except (OSError,ValueError,TypeError,RuntimeError) as exc:
            entry['header_retry_error']=str(exc)
    if len(image)==2 and len(xs)==6 and len(rows)>2:
        # Physical title and numbering rows identify the five-column layout.
        # Retry its damaged headings before concluding that there is no tariff.
        from scan_labels import column_read, view_for
        for i,row in enumerate(rows[:min(4,len(rows)-1)]):
            if 'наименован' not in row[1].casefold() or sum(
                    v.strip()==str(j) for j,v in enumerate(rows[i+1],1))<4:
                continue
            try:
                titles={j:view_for(image[1],xs,cells[i],j) for j in (2,3,4)}
                if not all(titles.values()):
                    break
                values=column_read(titles,tessdata)
                alt=row[:2]+[values.get(j,'') for j in (2,3,4)]
                new=vvo_header(alt,rows[i+1])
                if new and new['currency']=='RUB' and new['vat']!='UNKNOWN' and (
                        not found or (found[0]==i and found[1]['vat'] in ('UNKNOWN',new['vat'])
                        and found[1]['currency'] in ('UNKNOWN',new['currency']))):
                    found=(i,new)
                    recovered=(i,new,row,'GRID_HEADER_CUES',None)
                    entry['isolated_header']=alt
            except (OSError,ValueError,TypeError,RuntimeError) as exc:
                entry['header_retry_error']=str(exc)
            break
    if found is None:
        return [],[{"page":page_no,"issue":"OCR_NO_SUPPORTED_TARIFF_GRID"}],entry,None
    off,hdr=found
    isolated=False
    isolated_rejected=[]
    page_text=entry['text'].casefold()
    if image and page_no==1 and off>=0 and len(xs)==7 and 'международный аэропорт владивосток' in page_text and 'для российских эксплуатантов' in page_text:
        reread=reread_vvo_airport_table(image[0],rows,cells,xs,off,tessdata)
        if reread is not None:
            rows,hdr,isolated_rejected=reread
            isolated=True
            entry['numeric_read']='ISOLATED_CELLS'
    if (len(image)==2 and len(xs)==7 and
            (hdr['n'],hdr['u'],hdr['v'],hdr['date'],hdr['note'])==(1,2,3,4,5) and hdr['currency'] in ('RUB','USD')):
        from adaptive_scan import refine, reread_text, crosscheck_cells
        adjusted=[r.copy() for r in rows]
        try:
            audit={} if isolated else refine(adjusted,cells,xs,off+1,image,tessdata,
                       lambda i:bounded_row_columns(cells[i],xs,vr,(0,2,3,4)))
            if not isolated:
                crosscheck_cells(adjusted,cells,xs,off+1,image[1],tessdata,audit)
            if hdr['currency']=='RUB':
                reread_text(adjusted,cells,xs,off+1,image,tessdata,words,audit)
            rows=adjusted
            entry['adaptive_read']=audit
        except (OSError,ValueError,RuntimeError,TypeError) as exc:
            entry['adaptive_read']={'error':str(exc)}
    if (len(image)==2 and hdr['n']==1 and hdr['u']==2 and
            (hdr['width'],hdr['v']) in ((5,4),(6,3))):
        from scan_labels import read_descriptions
        first=off+1
        if first<len(rows) and sum(v.strip()==str(j) for j,v in enumerate(rows[first],1))>=4:
            first+=1
        audit=entry.setdefault('adaptive_read',{})
        adjusted=[r.copy() for r in rows]
        label_audit={}
        try:
            read_descriptions(adjusted,cells,xs,first,image[1],tessdata,hdr,label_audit,source_page=page)
        except (OSError,ValueError,TypeError,RuntimeError) as exc:
            audit['label_error']=str(exc)
        else:
            rows=adjusted
            audit.setdefault('corrections',[]).extend(label_audit.get('corrections',[]))
            audit['labels']=label_audit.get('labels',[])
    sig=tuple(hdr[k] for k in ("n","u","v","cur","date","note","conditions","vat","currency","width"))
    relative=[x/w for x in xs]
    trail={}
    if active and active[0]==sig and active[3]==page_no-1 and len(active[2])==len(relative) and max(abs(a-b) for a,b in zip(active[2],relative))<.035:
        trail=active[1]
    attach_merged_notes(rows,cells,hdr["note"],words,xs,hr,angle,w,h,page.rect)
    entry["recognized_header_row"]=off+1 if off>=0 else None
    entry["raw_header"]=recovered[2] if recovered else rows[off]
    if recovered:
        entry["header_origin"]=recovered[3]
        if recovered[4]:
            entry["header_bbox"]=pdf_box(recovered[4],angle,w,h,page.rect)
    out=[]
    rejected=isolated_rejected
    section_ids=set()
    recovery_contexts={}
    table_bbox=pdf_box([xs[0],ys[0],xs[-1],ys[-1]],angle,w,h,page.rect)
    for i,r in enumerate(rows[off+1:],off+1):
        if recovered and hdr['width']==5 and i==off+1:
            # The five ordinal cells were part of the header proof, not data.
            continue
        code=item_id(r,hdr)
        unit=r[hdr['u']]
        raw=r[hdr['v']]
        if code and r[hdr['n']] and not unit and not raw:
            section_ids.add(code)
        if not code or (code in section_ids and (unit or raw)):
            # Shaded section headings and column numbers are not rates.
            if unit and raw and any(c.isdigit() for c in raw):
                rejected.append({"row":i+1,"reason":"OCR_ITEM_UNREADABLE_OR_MERGED","cells":r})
                if not code:
                    recovery_contexts[i]=dict(trail)
            continue
        rr=row_candidates([r],hdr,trail,meta,page_no,table_bbox,i)
        if recovered and rr:
            # Empty OCR price cells and merged section headings are evidence,
            # not additional recovered tariff amounts. A vertical boundary on
            # both sides of each data column must be visible in the row.
            if not raw:
                rejected.append({"row":i+1,"reason":"OCR_RECOVERED_RATE_CELL_EMPTY","cells":r})
                continue
            if not bounded_row_columns(cells[i],xs,vr,(hdr['u'],hdr['v'])):
                rejected.append({"row":i+1,"reason":"OCR_RECOVERED_MERGED_DATA_CELLS","cells":r})
                continue
        for rec in rr:
            rate_cell=cells[i]["cells"][hdr["v"]]
            rec.update(extraction_method="OCR_GRID",row_bbox=cells[i]["bbox"],
                       rate_bbox=rate_cell["bbox"],ocr_rate_confidence=rate_cell["min_confidence"],
                       ocr_review="REQUIRED",ocr_backend=entry["ocr_backend"])
            if "merged_note_bbox" in cells[i]:
                rec["note_bbox"]=cells[i]["merged_note_bbox"]
            if rec["rate_kind"] in ("NUMERIC","PERCENT") and (isolated or rate_cell["min_confidence"] is None or rate_cell["min_confidence"]<50):
                rec["rate"]=""
                rec["rate_kind"]="OCR_UNCERTAIN"
                rec["ocr_review"]="CONFIDENCE_UNAVAILABLE" if isolated or rate_cell["min_confidence"] is None else "LOW_RATE_CONFIDENCE"
            out.append(rec)
    attempts=[]
    if separate and len(image)==2 and not isolated:
        attempts=recover_scan_numbers(out,rejected,rows,cells,xs,vr,hdr,recovery_contexts,
                                     meta,page_no,table_bbox,image,tessdata,entry['ocr_backend'],section_ids)
        if attempts:
            entry['numeric_recovery']=attempts
    entry["rejected_rows"]=rejected
    issues=[{"page":page_no,"issue":"OCR_GRID_REVIEW_REQUIRED","candidates":len(out),"rejected_rows":len(rejected)}]
    if attempts:
        issues[0].update(numeric_attempts=len(attempts),
                         recovered_items=sum(a['outcome']=='ITEM_AND_PRICE_RECOVERED' for a in attempts),
                         recovered_amounts=sum(a['outcome']=='PRICE_RECOVERED' for a in attempts))
    corrections=entry.get('adaptive_read',{}).get('corrections',[])
    if corrections:
        issues[0].update(numeric_attempts=len(attempts)+len(corrections),
                         recovered_items=issues[0].get('recovered_items',0)+sum(x['column']==1 for x in corrections),
                         recovered_amounts=issues[0].get('recovered_amounts',0)+sum(x['column']==hdr['v']+1 for x in corrections),
                         recovered_dates=sum(hdr['date'] is not None and x['column']==hdr['date']+1 for x in corrections),
                         recovered_text=sum(x['column'] in (2,3) for x in corrections))
    if not out:
        issues.append({"page":page_no,"issue":"OCR_NO_TARIFF_ROWS"})
    return out,issues,entry,(sig,trail,relative,page_no)

