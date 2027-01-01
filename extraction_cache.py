"""Conservative online extraction cache. Never caches approvals or failed parsing."""
import hashlib
import json
import sys
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCES = ('extraction_cache.py', 'data_collector.py', 'document_router.py',
           'tariff_parser.py', 'scan_table.py', 'scan_digits.py', 'adaptive_scan.py', 'scan_labels.py', 'adaptive_tables.py', 'ocr_support.py',
           'row_evidence.py', 'tariff_normalizer.py', 'international_tariffs.py')
STABLE_ISSUES = {'INTL_SCOPE_REVIEW', 'NO_SUPPORTED_TARIFF_TABLE_OR_APPENDIX', 'NO_TARIFF_ROWS',
                 'OCR_GRID_REVIEW_REQUIRED', 'OCR_NO_SUPPORTED_TARIFF_GRID',
                 'OCR_NO_TARIFF_ROWS'}

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def checksum(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()

def fingerprint(ocr, tessdata):
    """Invalidate on parser, runtime, OCR model or engine changes; once per run."""
    try:
        parts = {'sources': {name: sha(ROOT/name) for name in SOURCES},
                 'python': sys.version, 'platform': sys.platform, 'ocr': bool(ocr)}
        for name in ('PyMuPDF', 'numpy', 'Pillow', 'openpyxl', 'xlrd',
                     'python-docx', 'odfpy', 'defusedxml', 'lxml'):
            try: parts[name] = version(name)
            except PackageNotFoundError: parts[name] = None
        if ocr:
            from ocr_support import locate_tessdata, embedded_ready
            from scan_table import locate_tesseract
            data = locate_tessdata(tessdata)
            if not data: return None
            exe = locate_tesseract()
            embedded = embedded_ready(data)
            if not exe and not embedded: return None
            parts.update(models={n: sha(Path(data)/n) for n in ('rus.traineddata', 'eng.traineddata')},
                         external=sha(Path(exe)) if exe else None, embedded=embedded)
        return checksum(parts)
    except (OSError, ValueError, TypeError):
        return None

def _read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def _proof(folder, digest, count, issues):
    evidence_path = folder/(digest+'.evidence.json')
    diag_path = folder/(digest+'.extraction.json')
    evidence, diag = _read(evidence_path), _read(diag_path)
    if (evidence.get('sha256') != digest or not evidence.get('pages') or
        diag.get('sha256') != digest or diag.get('candidates') != count or
        diag.get('retained_evidence_count') != count or diag.get('issues') != issues):
        return None
    return {'evidence': sha(evidence_path), 'diagnostic': sha(diag_path)}

def _valid(rows, issues, airport, digest):
    return (isinstance(rows, list) and bool(rows) and isinstance(issues, list) and
            all(isinstance(i, dict) and i.get('issue') in STABLE_ISSUES for i in issues) and
            all(isinstance(r, dict) and r.get('airport') == airport and
                r.get('sha256') == digest and r.get('status') == 'REVIEW' and
                r.get('calculable') is False and not r.get('ocr_verified') for r in rows))

def load(folder, airport, digest, signature, original):
    if not signature: return None
    try:
        value = _read(folder/(digest+'.parse-cache.json'))
        payload = value['payload']
        if (value['checksum'] != checksum(payload) or payload['signature'] != signature or
            payload['airport'] != airport or payload['sha256'] != digest or sha(original) != digest):
            return None
        rows, issues = payload['rows'], payload['issues']
        proof = _proof(folder, digest, len(rows), issues)
        if proof and proof == payload['proof'] and _valid(rows, issues, airport, digest):
            return rows, issues
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return None

def save(folder, airport, digest, signature, original, rows, issues, save_json):
    if not signature or not _valid(rows, issues, airport, digest): return
    try:
        if sha(original) != digest: return
        proof = _proof(folder, digest, len(rows), issues)
        if not proof: return
        payload = {'signature': signature, 'airport': airport, 'sha256': digest,
                   'rows': rows, 'issues': issues, 'proof': proof}
        save_json(folder/(digest+'.parse-cache.json'), {'payload': payload, 'checksum': checksum(payload)})
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        # Cache is optional. Retained originals and primary evidence remain authoritative.
        pass
