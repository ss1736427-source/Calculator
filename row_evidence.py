"""Integrity of extracted row values, distinct from tariff applicability and source authenticity."""
import hashlib
import json

# All persisted extraction and normalization inputs that can affect a tariff.
# URL, observation time, archive status and date_state are mutable provenance/UI fields.
FIELDS = (
    'airport', 'sha256', 'page', 'table_bbox', 'row', 'item', 'label', 'context',
    'unit', 'rate', 'rate_raw', 'rate_kind', 'currency', 'vat', 'role',
    'effective_date', 'document_effective_hint', 'row_note', 'conditions',
    'status', 'calculable', 'service_code_hint', 'unit_code_hint',
    'date_candidate', 'date_basis', 'document_scope_hint', 'extraction_method',
    'row_bbox', 'rate_bbox', 'note_bbox', 'ocr_rate_confidence', 'ocr_review', 'ocr_backend',
)

def checksum(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                      separators=(',', ':')).encode('utf-8')).hexdigest()

def csv_value(value):
    # Match the collector's CSV representation, including spreadsheet escaping.
    value = '' if value is None else str(value)
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value

def row_hash(row):
    return checksum([csv_value(row.get(field)) for field in FIELDS])

def bind_rows(rows, pages):
    """Fingerprint normalized values while preserving the original evidence."""
    from tariff_normalizer import enrich
    hashes = []
    for row in rows:
        digest = row_hash(enrich(row))
        row['row_evidence_hash'] = digest
        hashes.append(digest)
    payload = {'version': 1, 'pages_sha256': checksum(pages), 'rows': sorted(hashes)}
    return {**payload, 'checksum': checksum(payload)}

def read_manifest(evidence):
    """Return state and verified set of row fingerprints; invalid never falls back."""
    if 'row_manifest' not in evidence:
        return 'LEGACY_DOCUMENT_ONLY', set()
    try:
        m = evidence['row_manifest']
        payload = {key: m[key] for key in ('version', 'pages_sha256', 'rows')}
        hashes = payload['rows']
        if (payload['version'] != 1 or not isinstance(hashes, list)
                or any(not isinstance(h, str) or len(h) != 64 for h in hashes)
                or m['checksum'] != checksum(payload)
                or payload['pages_sha256'] != checksum(evidence['pages'])):
            raise ValueError('row manifest integrity')
        return 'BOUND', set(hashes)
    except (KeyError, AttributeError, TypeError, ValueError):
        return 'EVIDENCE_CORRUPT', set()

def row_status(row, state, hashes):
    recorded = row.get('row_evidence_hash')
    if state == 'LEGACY_DOCUMENT_ONLY':
        return 'ROW_MISMATCH' if recorded else state
    if state != 'BOUND':
        return state
    digest = row_hash(row)
    if (recorded and recorded != digest) or digest not in hashes:
        return 'ROW_MISMATCH'
    return 'ROW_MATCH'
