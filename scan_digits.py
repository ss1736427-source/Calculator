"""Read isolated printed numeric cells from a ruled scan for review."""
from functools import lru_cache
import re

import numpy as np
from PIL import Image
import pymupdf


def glyph(mask):
    image = Image.fromarray(mask.astype(np.uint8) * 255)
    image = image.crop(image.getbbox())
    sample = np.asarray(image.resize((16, 24), Image.Resampling.BILINEAR), dtype=np.float32) / 255
    return sample, image.width / image.height, image.height


@lru_cache(maxsize=1)
def digit_templates():
    # Base 14 PDF fonts are available on every supported installation.
    templates = {digit: [] for digit in '0123456789'}
    with pymupdf.open() as doc:
        for font in ('tiro', 'tibo', 'helv', 'hebo'):
            for digit, samples in templates.items():
                page = doc.new_page(width=40, height=48)
                page.insert_text((4, 37), digit, fontsize=32, fontname=font)
                raster = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), colorspace=pymupdf.csGRAY, alpha=False)
                pixels = np.frombuffer(raster.samples, dtype=np.uint8).reshape((raster.height, raster.width))
                sample, aspect, _ = glyph(pixels < 160)
                samples.append((sample, aspect))
    return templates


def read_at_threshold(pixels, threshold):
    ink = pixels < threshold
    runs = np.flatnonzero(np.diff(np.r_[False, ink.any(axis=0), False])).reshape(-1, 2)
    pieces = [glyph(ink[:, a:b]) for a, b in runs if b-a >= 2 and int(ink[:, a:b].sum()) >= 6]
    if not pieces or len(pieces) > 16:
        return ''
    height = max(h for _, _, h in pieces)
    digits = []
    for sample, aspect, size in pieces:
        if size <= height * .34 and .40 < aspect < 2:
            digits.append('.')
            continue
        if size < height * .65:
            return ''
        ranks = sorted((min(np.abs(sample-ref).mean() + .17*abs(aspect-r) for ref, r in refs), digit)
                       for digit, refs in digit_templates().items())
        (score, best), (second, _) = ranks[:2]
        if score > .49 or second-score < .008:
            return ''
        digits.append(best)
    return ''.join(digits)


def read_numeric_cell(image, x0, y0, x1, y1, pattern, thresholds=(160, 175, 190)):
    """Require at least two agreeing reads and reject any conflicting valid read."""
    if x1-x0 < 24 or y1-y0 < 22:
        return ''
    crop = np.asarray(image.crop((x0+5, y0+5, x1-4, y1-5)))
    values = [value for threshold in thresholds if re.fullmatch(pattern, value := read_at_threshold(crop, threshold))]
    if len(values) < 2 or len(set(values)) != 1:
        return ''
    return values[0]


def canonical_numeric(value, kind):
    """Normalize explicit separators only. Never infer missing digits or dots."""
    value = (value or '').strip()
    if len(value.splitlines()) != 1:
        return ''
    value = ' '.join(value.split())
    if kind == 'ITEM':
        if not re.fullmatch(r'[0-9]+(?:\s*\.\s*[0-9]+){0,5}\.?', value):
            return ''
        return re.sub(r'\s+', '', value).rstrip('.')
    if kind == 'AMOUNT':
        if not re.fullmatch(r'(?:[0-9]{1,8}|[0-9]{1,3}(?: [0-9]{3}){1,2})[.,][0-9]{2}', value):
            return ''
        return value.replace(' ', '').replace(',', '.')
    raise ValueError('Unknown numeric cell kind')


def read_cell_english(image, bounds, tessdata):
    """Read the isolated image using the same bundled English OCR model.

    No CLI, locale-specific character substitutions or guessed punctuation.
    """
    from PIL import ImageOps
    from ocr_support import embedded_tessdata_path

    x0,y0,x1,y1=bounds
    crop=ImageOps.expand(image.crop((x0+5,y0+5,x1-4,y1-5)).convert('RGB'),border=20,fill='white')
    pix=pymupdf.Pixmap(pymupdf.csRGB,crop.width,crop.height,crop.tobytes(),False)
    pix.set_dpi(250,250)
    with pymupdf.open('pdf',pix.pdfocr_tobytes(language='eng',tessdata=embedded_tessdata_path(tessdata))) as doc:
        return doc[0].get_text().strip()


def isolated_numeric_agreement(clean, original, bounds, kind, tessdata):
    """Require independent glyph/Tesseract agreement; any valid conflict vetoes.

    Both cleaned and original deskewed pixels are used. A failed auxiliary OCR
    read must not destroy the primary page extraction.
    """
    patterns={'ITEM':r'[0-9]+(?:\.[0-9]+){0,5}\.?','AMOUNT':r'[0-9]{1,8}\.[0-9]{2}'}
    result={'kind':kind,'glyph':{},'ocr':{},'value':'','status':'UNREADABLE'}
    x0,y0,x1,y1=bounds
    if x1-x0<24 or y1-y0<24:
        return result
    variants=(('clean',clean),('original',original))
    try:
        for label,image in variants:
            result['glyph'][label]=read_numeric_cell(image,*bounds,patterns[kind])
        glyphs={canonical_numeric(v,kind) for v in result['glyph'].values()}-{''}
        if len(glyphs)>1:
            result['status']='CONFLICT'
            return result
        if not glyphs:
            return result
        for label,image in variants:
            result['ocr'][label]=read_cell_english(image,bounds,tessdata)
        readings={canonical_numeric(v,kind) for v in result['ocr'].values()}-{''}
        if readings and readings!=glyphs:
            result['status']='CONFLICT'
        elif readings==glyphs:
            result.update(value=next(iter(glyphs)),status='AGREED_REVIEW')
    except (OSError,ValueError,RuntimeError,TypeError) as exc:
        result.update(value='',status='READ_FAILED',error=str(exc))
    return result
