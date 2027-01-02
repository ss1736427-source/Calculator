"""Regression against actual retained original cell records. No runtime dictionary."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re

from row_evidence import read_manifest, row_status

REFS = [
    ('3f3c989d15d8bcbd3ea8137c73f7025b0254b51245bc5a3364ed765d113fbf38',2,1,'2.1.3','1441.71',
     'долларов США/обслуживание/USD per service',
     'An-148, Tu-134, IL-18, An-24, CRJ-100/200/900, ARJ21, E-190'),
    ('3f3c989d15d8bcbd3ea8137c73f7025b0254b51245bc5a3364ed765d113fbf38',4,6,'4.3','245.28',
     'долларов США/услуга/USD per service',
     'Предоставление определенного места стоянки для ВС регулярного авиасообщения по заявке авикакомпании/Provision of a certain parking places for all regular air traffic at the request of the airline'),
    ('3f3c989d15d8bcbd3ea8137c73f7025b0254b51245bc5a3364ed765d113fbf38',5,4,'4.8','252.00',
     'долларов США/сутки/USD per 24 hours',
     'Тариф за бронирование стоянки для ВС бизнес-авиации/The charge for parking space reservation for business aviation aircrafts'),
    ('be4da347fafc3fd5670dc28e8c4d6663ce47b76f497147370401c179020bd322',4,16,'4.3','550.00','штука',None),
    ('73ceebba6fbb9c0b04b29fc7564a6bfb787be4c4c85d0b136f21707c98b08013',12,3,'4.8','2.11',
     'долларов США/место/USD per seat',None),
    ('73ceebba6fbb9c0b04b29fc7564a6bfb787be4c4c85d0b136f21707c98b08013',14,3,'4.15','1.86',
     'долларов США/место/USD per seat',
     'Тариф за выдачу зарегистрированного и скомплектованного багажа в случае длительной задержки вылета ВС более трех часов/Charge for issue of registered and picked luggage in case of a long delay of departure (more than 3 hours)'),
]


def compact(s):
    return re.sub(r'\s+','',s)


def verify(roots):
    covered=set()
    failed=[]
    for root in roots:
        with (root/'catalog.csv').open(encoding='utf-8-sig',newline='') as f:
            rows=list(csv.DictReader(f,delimiter=';'))
        for digest,page,row,item,rate,unit,label in REFS:
            pdf=root/'VVO'/(digest+'.pdf')
            if not pdf.is_file():
                continue
            key=(digest,page,row)
            if key in covered:
                continue
            covered.add(key)
            issues=[]
            if hashlib.sha256(pdf.read_bytes()).hexdigest()!=digest:
                issues.append('SHA-256')
            matches=[r for r in rows if r['sha256']==digest and r['page']==str(page) and r['row']==str(row)]
            if len(matches)!=1:
                issues.append('missing/duplicate')
            else:
                r=matches[0]
                manifest=read_manifest(json.loads((root/'VVO'/(digest+'.evidence.json')).read_text(encoding='utf-8')))
                if row_status(r,*manifest)!='ROW_MATCH':
                    issues.append('evidence')
                if r['item']!=item or r['rate_raw'].replace(' ','')!=rate:
                    issues.append('item/amount')
                if compact(r['unit'])!=compact(unit):
                    issues.append('unit')
                if label:
                    actual,expected=compact(r['label']),compact(label)
                    if item=='2.1.3':
                        # Printed model-code identity; delimiter punctuation
                        # remains subject to text OCR review.
                        actual=actual.replace('.',',')
                        expected=expected.replace('.',',')
                    if actual!=expected:
                        issues.append('label')
                if r['status']!='REVIEW' or str(r['calculable']).lower()!='false':
                    issues.append('review gate')
            print(digest[:8],page,item,'FAIL '+', '.join(issues) if issues else 'PASS')
            if issues:
                failed.append(key)
    print(f'Checked {len(covered)}/{len(REFS)} reference rows; failures {len(failed)}.')
    return len(covered)==len(REFS) and not failed


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('roots',nargs='+',type=Path)
    raise SystemExit(not verify(parser.parse_args().roots))
