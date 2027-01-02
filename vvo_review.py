"""Local source confirmations for the tested VVO passenger-flight tariff rules."""
import csv
import hashlib
import io
import json
import re
from decimal import Decimal
from pathlib import Path

from data_collector import now, save_json


AIRPORT_532 = '4fff9124bc02cc974540ce40a2d9e36066bb4e2500401da91f25948afe4a9874'
TERMINAL_797 = '142b875ad2571e2c85fe181ee802b371d6bf1b31d3c232ac652f9f7e06dd4954'

# These profiles cover the original editions inspected for the VVO test. A
# changed PDF or unreviewed item cannot inherit the calculation rules.
PROFILES = {
    (AIRPORT_532, '1.1.3'): ('LANDING', 'MTOW_TONNE', 'AIRPLANE_OVER_12'),
    (AIRPORT_532, '1.2.3'): ('SECURITY', 'MTOW_TONNE', 'AIRPLANE_OVER_12'),
    (AIRPORT_532, '2.1.1.1'): ('PASSENGER_HANDLING', 'PASSENGER', 'DOMESTIC_ADULT'),
    (TERMINAL_797, '1.1.1.1'): ('TERMINAL', 'PASSENGER', 'DOMESTIC_ADULT'),
    (AIRPORT_532, '1.3'): ('PARKING', 'PERCENT', 'PASSENGER_AIRPLANE_PARKING'),
}


def rate_decimal(value):
    value = str(value).strip().replace(',', '.')
    return Decimal(value) if re.fullmatch(r'\d{1,8}(?:\.\d{1,2})?', value) else None


def catalog_text(folder):
    path = folder / 'catalog.csv'
    inputs = (folder / 'candidates.csv', folder / 'archive_candidates.csv')
    if not path.is_file() or any(p.is_file() and p.stat().st_mtime_ns > path.stat().st_mtime_ns for p in inputs):
        return ''
    return path.read_text(encoding='utf-8-sig')


def stored_reviews(folder):
    path = folder / 'vvo_ocr_reviews.json'
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding='utf-8'))
    return value if isinstance(value, dict) else {}


def original_is_valid(folder, sha):
    try:
        original = folder / 'VVO' / (sha + '.pdf')
        return original.is_file() and hashlib.sha256(original.read_bytes()).hexdigest() == sha
    except OSError:
        return False


def reviewable_rows(folder: Path, contents: str):
    originals = {}
    for row in csv.DictReader(io.StringIO(contents), delimiter=';'):
        if row.get('airport') != 'VVO' or row.get('extraction_method') != 'OCR_GRID':
            continue
        sha = row['sha256']
        profile = PROFILES.get((sha, row.get('item')))
        if not profile:
            continue
        service, unit, rule = profile
        amount = rate_decimal(row.get('rate_raw', '').replace(' ', ''))
        if (row.get('rate_check')=='CONFLICT' or row.get('page') != '1' or row.get('archive_only', '').casefold() == 'true'
                or row.get('source_integrity') != 'SHA256_OK' or row.get('evidence_status') != 'EVIDENCE_MATCH'
                or row.get('document_consumer') != 'RUSSIAN_OPERATOR' or row.get('source_url_status') not in ('ONLINE', 'DECLARED')
                or row.get('service_code') != service or row.get('unit_code') != unit
                or row.get('vat') != 'EXCLUDED' or not row.get('rate_bbox') or not amount or not row.get('catalog_id')):
            continue
        label = row['label'].casefold()
        if rule == 'AIRPLANE_OVER_12' and not ('самолет' in label.replace('ё', 'е') and 'свыше 12' in label):
            continue
        if rule == 'DOMESTIC_ADULT' and not (row.get('route_scope') == 'DOMESTIC' and 'взрослого пассажира' in label and 'от 12' in label):
            continue
        if rule == 'PASSENGER_AIRPLANE_PARKING' and not ('% в час' in row['unit'] and 'сбора за взл' in row['unit']):
            continue
        if sha not in originals:
            originals[sha] = original_is_valid(folder, sha)
        if not originals[sha]:
            continue
        bound_fields = ('catalog_id', 'sha256', 'page', 'item', 'row_bbox', 'rate_bbox', 'label', 'context', 'unit', 'rate_raw',
                        'effective_from', 'effective_to', 'source_url_status')
        proof = hashlib.sha256(json.dumps([rule, *(row.get(k) for k in bound_fields)], ensure_ascii=False).encode()).hexdigest()
        yield dict(id=row['catalog_id'], sha256=sha, item=row['item'], page=row['page'], rate_raw=row['rate_raw'],
                   label=row['label'], context=row['context'], unit_text=row['unit'], rate=str(amount),
                   service=service, unit=unit, rule=rule, proof=proof)


# The checked semantic profiles are not transferable to another edition.
# The 532 original was inspected against these exact printed rows & dates.
# No price is stored here: amounts must be obtained from pixels.
AUTO_532_ROWS={'1.1.3':'6','1.2.3':'11','1.3':'13','2.1.1.1':'18'}


def auto_confirmed(folder, row, config):
    from row_evidence import read_manifest, row_hash, checksum
    if (not config or row.get('sha256')!=AIRPORT_532 or AUTO_532_ROWS.get(row.get('item'))!=row.get('row')
            or row.get('row_evidence_status')!='ROW_MATCH'
            or row.get('rate_check')!='MATCH' or row.get('rate_item_check')!='MATCH'
            or row.get('effective_date')!='2023-02-03' or row.get('effective_from')!='2026-08-11'
            or row.get('effective_to')!='UNKNOWN' or row.get('role')=='INCLUDED_COMPONENT'
            or row.get('price_conflict')=='True'):
        return False
    try:
        if rate_decimal(row['rate_raw'].replace(' ',''))!=rate_decimal(row['rate_observed']):
            return False
        base=folder/'VVO'/AIRPORT_532
        ev=json.loads(base.with_suffix('.evidence.json').read_text(encoding='utf-8'))
        state,hashes=read_manifest(ev)
        digest=row_hash(row)
        saved=json.loads(base.with_suffix('.rate-check.json').read_text(encoding='utf-8'))
        proof=saved['results'].get(digest)
        return bool(ev['sha256']==AIRPORT_532 and state=='BOUND' and digest in hashes
                    and saved.get('manifest')==ev['row_manifest']['checksum']
                    and saved.get('signature')==config[1]
                    and saved['checksum']==checksum(saved['results'])
                    and proof=={'rate_check':'MATCH','rate_observed':row['rate_observed'],'rate_item_check':'MATCH'})
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return False


def review_state(folder, contents):
    saved = stored_reviews(folder)
    rows={r.get('catalog_id'):r for r in csv.DictReader(io.StringIO(contents),delimiter=';')}
    from rate_verification import configuration
    config=configuration() if any(r.get('sha256')==AIRPORT_532 and r.get('rate_check')=='MATCH' for r in rows.values()) else None
    return [dict(row, auto_verified=auto_confirmed(folder,rows[row['id']],config),
                 verified_at=saved[row['id']]['verified_at']
                 if saved.get(row['id'], {}).get('proof') == row['proof'] else None)
            for row in reviewable_rows(folder, contents)]


def save_review(folder, request):
    if not isinstance(request, dict):
        raise ValueError('Некорректные данные сверки')
    row = next((r for r in reviewable_rows(folder, catalog_text(folder))
                if r['id'] == request.get('id') and r['proof'] == request.get('proof')), None)
    if row is None:
        raise ValueError('Строка или оригинал изменились. Обновите результаты')
    reviews = stored_reviews(folder)
    action = request.get('action')
    if action == 'revoke':
        reviews.pop(row['id'], None)
    elif action == 'confirm' and request.get('checked') is True:
        if rate_decimal(request.get('rate')) != rate_decimal(row['rate']):
            raise ValueError('Введённая ставка отличается от извлечённой. Строка остаётся на сверке')
        reviews[row['id']] = {**row, 'verified_at': now()}
    else:
        raise ValueError('Подтвердите сверку строки с оригиналом')
    save_json(folder / 'vvo_ocr_reviews.json', reviews)
