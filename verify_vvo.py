"""Regression reference transcribed from the printed columns of VVO orders 532 and 797.
The application never imports this test oracle. Run after collection or replay.
"""
from pathlib import Path
import csv
import json
import hashlib
import argparse
from row_evidence import read_manifest, row_status

DIGEST='4fff9124bc02cc974540ce40a2d9e36066bb4e2500401da91f25948afe4a9874'
PAGES=[
    ('1.1.1 1.1.2 1.1.3 1.1.4 1.2.1 1.2.2 1.2.3 1.2.4 1.3 2.1.1.1 2.1.1.2 2.1.2.1 2.1.2.2',
     '128.50 257.00 514.00 257.00 98.25 196.50 393.00 196.50 5.00 292.00 146.00 725.00 362.50'),
    ('2.2.1 2.2.2 2.3 2.4.1 2.4.2 2.4.3 2.4.4 2.5 2.6 2.7.1 2.8.1 2.8.2 2.8.3 2.8.4',
     '86.28 46.77 11871.07 776.50 138.28 53.19 291.93 339.91 339.91 2824.72 7701.32 5889.25 3802.15 2415.31'),
    ('2.8.5 2.8.6 2.8.7 2.8.8 2.9 2.10 2.11.1 2.11.2 2.11.3 2.11.4 2.11.5 2.11.6 2.12 2.13',
     '1857.93 813.14 164.28 60.28 88880.62 89471.57 25966.16 3063.46 5117.59 13912.05 6360.94 6681.16 0.47 3165.10'),
    ('2.14 3.1.1 3.1.2 3.1.3 3.2 3.3 3.4',
     '20000.00 5663.63 5663.63 4318.64 1732.65 1122.80 26334.91'),
    ('3.5 3.6 3.7.1 3.7.2 3.7.3 3.8.1 3.8.2 3.8.3 3.9.1 3.9.2 3.9.3 3.9.4 3.9.5 3.9.6 3.9.7 3.9.8 3.9.9',
     '100000.00 9.84 784.78 1025.88 1022.34 2645.07 2052.95 1315.45 93.37 133.55 50.82 33.09 35.46 33.09 16.55 164.28 29.55'),
]


def check(root):
    folder=root/'VVO'
    if hashlib.sha256((folder/(DIGEST+'.pdf')).read_bytes()).hexdigest()!=DIGEST:
        return ['Wrong edition']
    manifest=read_manifest(json.loads((folder/(DIGEST+'.evidence.json')).read_text(encoding='utf-8')))
    with (root/'catalog.csv').open(encoding='utf-8-sig',newline='') as f:
        rows=[r for r in csv.DictReader(f,delimiter=';') if r['sha256']==DIGEST and r['airport']=='VVO']
    errors=[]
    if len(rows)!=65:
        errors.append(f'count {len(rows)} / 65')
    for page,(ids,amounts) in enumerate(PAGES,1):
        for item,price in zip(ids.split(),amounts.split(),strict=True):
            matches=[r for r in rows if r['page']==str(page) and r['item']==item]
            if len(matches)!=1:
                errors.append(f'{item} found {len(matches)} times')
                continue
            r=matches[0]
            date=('2023-02-03' if page==1 else '2026-03-01' if item in ('2.3','2.11.6','3.6')
                  else '2026-08-11' if item=='2.14' else '2026-01-01')
            if r['rate_raw'].replace(' ','')!=price or r['effective_date']!=date:
                errors.append(f"{item} {r['rate_raw']} / {r['effective_date']} expected {price} / {date}")
            if row_status(r,*manifest)!='ROW_MATCH' or r['vat']!='EXCLUDED':
                errors.append(f'{item} evidence or VAT')
            if item=='1.3':
                if '%' not in r['unit']:errors.append('1.3 percentage')
            elif r['currency']!='RUB':errors.append(f'{item} currency')
            if item=='2.14' and (r['effective_from'],r['effective_to'],r['note_page'])!=('2026-08-29','2026-09-07','6'):
                errors.append('2.14 footnote')
            if item!='2.14' and r['effective_to']!='UNKNOWN':
                errors.append(f'{item} unexpected end')
    return errors


TERMINAL='142b875ad2571e2c85fe181ee802b371d6bf1b31d3c232ac652f9f7e06dd4954'
TERMINAL_PAGES=[
    ('1.1.1.1 1.1.1.2 1.1.2.1 1.1.2.2 2.1.1 2.1.2 2.2.1 2.2.2 2.3.1 2.3.2 2.4 2.5',
     '138.70 69.35 303.20 151.60 3197.09 827.32 289478.78 405350.41 13200.95 20626.01 10858.65 308.36'),
    ('2.6.1 2.6.2 2.6.3 2.7.1.1 2.7.1.2 2.7.1.3 2.8.1 2.8.2 2.9.1 2.9.2 2.10.1 2.10.2 2.11.1 2.11.2 2.11.3 2.11.4',
     '8615.97 8615.97 4765.50 25430.58 18957.99 12008.59 13076.85 20013.47 9932.14 14662.52 3697.51 7474.45 13502.76 13502.76 13502.76 13502.76'),
    ('2.12.1.1 2.12.1.2 2.12.1.3 2.12.2.1 2.12.2.2 2.12.2.3 2.12.3.1 2.12.3.2 2.12.3.3 2.13.1 2.14.1 2.14.2',
     '22674.34 38998.89 48793.61 30791.28 32412.65 50836.42 34909.88 38789.80 60841.52 403.81 572.73 509.46'),
    ('2.15.1 2.15.2 2.16.1 2.16.2 2.16.3 2.16.4 2.16.5 2.16.6 2.16.7 2.16.8 2.16.9 2.16.10 2.16.11 2.16.12 2.16.13 2.16.14 2.16.15 2.16.16 2.17.1 2.17.2 2.17.3 2.17.4 2.17.5',
     '15000.00 25000.00 102.82 143.01 62.64 2039.95 2684.67 390.26 426.66 476.30 1153.05 523.58 3213.56 8611.75 3951.98 19855.52 1532.89 983.61 4758.30 2885.00 2270.41 2957.09 925.42'),
    ('2.18 2.19 2.20.1.1 3.1.1 3.1.2 3.2 3.3 3.4 3.5 3.6 3.7 3.8 3.9 3.10',
     '3111.92 3613.04 1043.20 60.28 75.64 626.40 457.39 2661.62 1152.34 1716.11 859.24 26.00 39.00 356.93'),
    ('3.11 3.12 3.13 3.14.1 3.14.2 3.14.3.1 3.14.3.2 3.15 3.16 4.1.1 4.1.2',
     '184.38 7068.25 1106.25 476.30 1140.53 327.38 1964.30 8.27 356.93 6845.23 390.22'),
    ('4.2.1 4.3 4.4 4.5 5.1 5.2 5.3 5.4 5.5 5.6.1 5.6.2 5.7.1',
     '9465.77 14913.11 27678.85 20022.96 6509.51 2282.40 1443.09 2884.00 2758.54 6334.94 3800.96 25088.88'),
    ('5.8.1 5.8.2 5.9.1 5.9.2 5.9.3 5.10 5.11 5.12 5.13.1 5.14 5.15 5.16.1 5.17.1',
     '2246.61 5096.53 12857.33 15427.33 10.64 4610.56 1316.63 542.49 4978.13 10712.67 10712.67 97379.60 4154.35'),
    ('5.18.1 5.18.2 5.18.3 5.18.4 5.19 5.20 5.21 5.22.1 5.22.2 5.23 5.24.1 5.24.2 5.25.1 5.25.2 5.25.3 5.25.4 5.26.1 5.27.1 5.28 5.29 6.1.1',
     '56.73 56.73 288.38 107.55 13.00 69.73 24.82 5488.71 11688.91 138.28 1803.57 613.40 4601.10 9201.03 13101.27 16485.03 1686.56 9504.65 3946.34 90335.02 1070.79'),
    ('6.1.2 6.2.1 6.2.2 6.2.3 6.2.4 6.3.1 6.3.2 6.3.3 6.3.4 6.3.5 6.3.6 6.3.7 6.3.8 6.3.9 6.3.10 6.3.11 6.3.12 7.1 7.2 7.3 7.4.1 7.4.2',
     '1471.46 19498.85 46761.54 45499.28 1917.03 93.37 133.55 50.82 33.09 35.46 33.09 16.55 164.28 29.55 34.27 6469.68 2662.80 75.64 276.56 371.32 338.65 326.28'),
]

def terminal_date(page, item):
    if item.startswith('1.'):
        return '2015-06-14'
    if (page == 3 or item.startswith(('2.2.', '2.7.', '2.10.', '2.11.'))):
        return '2026-07-11'
    if item.startswith('2.15.'):
        return '2026-06-08'
    if item in ('2.16.16', '4.5'):
        return '2026-03-01'
    if item == '3.12':
        return '2026-10-12'
    if item in ('5.7.1', '5.27.1', '5.29'):
        return '2026-08-11'
    if item.startswith('7.4.'):
        return '2026-12-16'
    return '2026-01-01'


def check_terminal(root):
    folder=root/'VVO'
    if hashlib.sha256((folder/(TERMINAL+'.pdf')).read_bytes()).hexdigest()!=TERMINAL:
        return ['Wrong edition']
    manifest=read_manifest(json.loads((folder/(TERMINAL+'.evidence.json')).read_text(encoding='utf-8')))
    with (root/'catalog.csv').open(encoding='utf-8-sig',newline='') as f:
        rows=[r for r in csv.DictReader(f,delimiter=';') if r['sha256']==TERMINAL and r['airport']=='VVO']
    errors=[]
    if len(rows)!=156:
        errors.append(f'count {len(rows)} / 156')
    for page,(ids,amounts) in enumerate(TERMINAL_PAGES,1):
        for item,price in zip(ids.split(),amounts.split(),strict=True):
            matches=[r for r in rows if r['page']==str(page) and r['item']==item]
            if len(matches)!=1:
                errors.append(f'{item} found {len(matches)} times')
                continue
            r=matches[0]
            if r['rate_raw'].replace(' ','')!=price or r['effective_date']!=terminal_date(page,item):
                errors.append(f"{item} {r['rate_raw']} / {r['effective_date']}")
            if row_status(r,*manifest)!='ROW_MATCH' or r['vat']!='EXCLUDED' or r['currency']!='RUB':
                errors.append(f'{item} evidence, VAT or currency')
            if r['rate'] and r['rate']!=price:
                errors.append(f"{item} incorrect numeric rate {r['rate']}")
    return errors


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path,nargs='?',default=Path('output'))
    parser.add_argument('--terminal',action='store_true',help='check terminal price list 797 instead of 532')
    args=parser.parse_args()
    problems=(check_terminal if args.terminal else check)(args.folder)
    result='797 MATCH 156/156' if args.terminal else '532 MATCH 65/65 including percentage and footnote 4'
    print('\n'.join(problems) if problems else f'VVO {result} · item, page, rate, row date, VAT, currency')
    raise SystemExit(bool(problems))
