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
