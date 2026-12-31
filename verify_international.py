"""Read-only regression check against the selected tariff cells from 1 January 2027.

Run after offline replay. These constants are test expectations, never input to
collection, pricing or the UI. A change means inspect the source, not a bad price.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
from row_evidence import read_manifest, row_status

# Currency, start explicitly printed on the document, ordered price cells.
REFERENCE = {
    'SKL': ('GBP', 'UNKNOWN', '13.75 24.75 137.50 5.50 13.75'),
    'GUL': ('AUD', '2026-07-01', '19.91 21.91 11.30 12.43 11.30 12.43 16.95 18.64 28.24 31.07 20.00 22.00 100.00 110.00'),
    'TRG': ('NZD', 'UNKNOWN', '15.20 21.50 30.40 38.00 60.75 86.00 192.30 253.00 594.00 15.00 4.15'),
    'OAM': ('NZD', 'UNKNOWN', '11.00 13.20 16.50 22.00 44.00 99.00 13.20'),
    'TIU': ('NZD', 'UNKNOWN', '360.00 650.00 160.00 410.00 85.00 120.00 62.00 90.00 48.00 70.00 42.00 30.00 15.00 15.00 15.00 200.20 15.00 14.00'),
    'TLL': ('EUR', '2026-01-01', '7.50 10.50 2.94 0.48 2.87 1.53 0.64'),
    'TRN': ('EUR', 'UNKNOWN', '9.47 9.31 4.73 4.66 16.65 16.42 8.37 8.27 1.60 1.60 1.78 1.77 2.45 2.27 2.73 2.53'),
    'MEB': ('AUD', '2026-07-01', '31.17 21.76 24.43 24.43'),
}


def check(root, code, rows):
    currency, start, rates = REFERENCE[code]
    expected = rates.split()
    if len(rows) != len(expected):
        return [f'rows {len(rows)} / expected {len(expected)}']
    digests = {row['sha256'] for row in rows}
    if len(digests) != 1 or not re.fullmatch('[a-f0-9]{64}', rows[0]['sha256']):
        return ['expected a single document version']
    digest = rows[0]['sha256']
    pdf = code in ('TLL', 'TRN', 'MEB')
    prefix = root / code / digest
    if hashlib.sha256(prefix.with_suffix('.pdf' if pdf else '.html').read_bytes()).hexdigest() != digest:
        return ['original checksum']
    manifest = read_manifest(json.loads(prefix.with_suffix('.evidence.json').read_text(encoding='utf-8')))
    errors = []
    if len({r['catalog_id'] for r in rows}) != len(rows):
        errors.append('duplicate IDs')
    for i, (row, value) in enumerate(zip(rows, expected)):
        tax = {'SKL':'INCLUDED', 'TLL':'UNKNOWN', 'TRN':'UNKNOWN', 'MEB':'GST_EXCLUDED'}.get(code, 'GST_INCLUDED')
        if code == 'GUL' and i % 2 == 0:
            tax = 'GST_EXCLUDED'
        fields = dict(rate=value, currency=currency, effective_from=start, vat=tax,
                      status='REVIEW', calculable='False', source_integrity='SHA256_OK',
                      evidence_status='EVIDENCE_MATCH', row_evidence_status='ROW_MATCH',
                      extraction_method='INTL_PDF' if pdf else 'INTL_HTML')
        if code == 'TLL':
            fields['page'] = '6' if i < 4 else '7'
            fields['context'] = 'Tallinn · §7.' + '1223455'[i]
        if code == 'TRN':
            fields['context'] = 'Turin · ' + ('2027' if i % 2 else '2026')
            if not row['rate_bbox']:
                errors.append(f'{i+1} missing PDF coordinates')
        if code == 'TIU':
            terminal = i in (1, 3, 5, 7, 9, 11)
            fields['context'] = ('' if terminal else 'Non ') + 'Terminal Users $ 2026/2027 (GST inclusive)'
        if code == 'MEB':
            minimum = ['71.52', '42.05', '73.30', '24.43'][i]
            fields['conditions'] = f'Minimum charge ${minimum} AUD'
        if code == 'TRG':
            fields['unit'] = 'per landing' if i < 9 else 'per passenger'
        for key, target in fields.items():
            if row[key] != target:
                errors.append(f'{i+1} {key} {row[key]!r} / expected {target!r}')
        if not row['label'] or not row['unit'] or row_status(row, *manifest) != 'ROW_MATCH':
            errors.append(f'{i+1} evidence or missing field')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, default=Path('output_international'), nargs='?')
    root = parser.parse_args().folder
    try:
        with (root/'catalog.csv').open(encoding='utf-8-sig', newline='') as stream:
            rows = [r for r in csv.DictReader(stream,delimiter=';') if r['archive_only']=='False']
    except (OSError, KeyError) as exc:
        parser.error(str(exc))
    failed = False
    for code in REFERENCE:
        subset = [r for r in rows if r['airport']==code]
        try:
            errors = check(root, code, subset)
        except (OSError, KeyError, ValueError) as exc:
            errors = [str(exc)]
        failed |= bool(errors)
        print(code, len(subset), 'REVIEW ' + ' | '.join(errors[:4]) if errors else 'MATCH')
    return int(failed or any(r['airport'] not in REFERENCE for r in rows))


if __name__ == '__main__':
    raise SystemExit(main())
