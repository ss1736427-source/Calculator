"""Printed labels for fixed VVO originals. Standalone regression test, never a data source."""
from pathlib import Path
import argparse
import csv
import hashlib
import json

from row_evidence import read_manifest, row_status

TERMINAL_771='be4da347fafc3fd5670dc28e8c4d6663ce47b76f497147370401c179020bd322'
AIRPORT_532='4fff9124bc02cc974540ce40a2d9e36066bb4e2500401da91f25948afe4a9874'


def terminal_reference():
    # Physical page and row identify the reference even if OCR misreads the number.
    base='за 1 пассажира (от 2 лет и старше)'
    group='для группы 10 человек и более'
    for section,first,rates in [(1,5,[23000,19000,35500,29000]),(2,10,[18000,13000,29000,23000])]:
        for idx,suffix in enumerate(['',' - '+group,'',' '+group]):
            yield 1,first+idx,f'1.{section}.{idx+1}',base+suffix,'пассажир',rates[idx],2 if idx>=2 else 0
    for idx,rate in enumerate([37000,57000]):
        yield 1,14+idx,'1.2.'+str(5+idx),'одновременное обслуживание на вылет и прилет','пассажир',rate,2 if idx else 0
    yield 5,3,'4.5',('Тариф за доставку багажа пассажиру из зала выдачи багажа в общий зал аэровокзала '
                     '(услуга предоставляется пассажирам, покинувшим зону выдачи багажа без получения зарегистрированного багажа).'),'место',330,0
    for block,stem,rates in [
            (6,'Обработка и отправка документов на почту клиента',[330,550,890]),
            (7,'Распечатка документов с почты клиента',[330,440,780]),
            (8,'Распечатка документов с электронных приложений клиента',[280,420,780])]:
        row=5*(block-5)
        for i,count in enumerate([5,15 if block==8 else 10,30]):
            # 4.7.3 has no space between в and пачке in the print.
            tail='впачке' if (block,i)==(7,2) else 'в пачке'
            yield 5,row+i,f'4.{block}.{i+1}',f'{stem} до {count} листов {tail}','пачка',rates[i],0
        yield 5,row+3,f'4.{block}.4',stem+' за каждый 1 лист свыше 30 листов','лист',35,11
    services=[
        ('Заправка авиадвигателей маслом','килограмм',420),
        ('Проверка и дозаправка гидросистемы (Работа ИТС)','единица',5760),
        ('ГАЗ-2705','час',9600),('Унифицированный моторный подогреватель','час',9030),
        ('Моторный подогреватель','час',9500),('Аэродромный заправщик газами','час',4920),
        ('Установка для обработки санузлов','час',3810),('Противообледенительная установка','час',49490),
        ('MAZDA BONGO','час',1380),('Автогидроподъемник','час',6070),
        ('Экипировка 1 туалетной комнаты','единица',190),
        ('Замена матрассов-топперов в салоне бизнес-класса','единица',1870),
        ('Перчатки одноразовые латексные','пара',50)]
    for i,(label,unit,price) in enumerate(services):
        yield 12,i+4,f'7.7.{i+1}',label,unit,price,0
    yield 12,23,'8.3','Размещение рекламно-информационных материалов в корпоративной газете "Воздушные ворота"','квадратный сантиметр',60,0


def airport_reference():
    yield 2,3,'2.2.1','Тариф за предоставление DCS (АСТРА) для убывающих пассажиров','пассажир',86.28,0
    yield 2,14,'2.7.1','Тариф за персональную охрану ВС','час',2824.72,0
    yield 3,2,'2.8.5','Tu-154, A-320, A-319, B-737, An-12, YK-42, Tu-134, SSJ-100, GLF, An-148, GLEX','час',1857.93,0
    yield 3,3,'2.8.6','An-140, Falcon, An-24, An-26, CRJ, DH8','час',813.14,0


TERMINAL_862='73ceebba6fbb9c0b04b29fc7564a6bfb787be4c4c85d0b136f21707c98b08013'


def foreign_reference():
    for idx,(name,amount) in enumerate([('TOYOTA HIACE',116.25),('HYUNDAI County',122.04),
                                       ('FORD Transit',116.25),('WTJ5100JCR',34.47)],2):
        yield 9,idx,f'3.5.{idx}',name,'долларов США/ед./ USD per unit',amount,0
    yield 9,6,'3.6',('Тариф за доставку экипажа, сотрудников авиакомпаний к/от ВС на территории аэропорта / '
                     'Charge for transportation of crew, airline representatives or any authorized person to/from aircraft'),'долларов США/обслуживание / USD per service',54.57,0
    yield 9,10,'3.7.1.1.1','за 1 пассажира (от 2 лет и старше)/ per 1 adult (from 2 years and older)','долларов США/пасс./ USD per PAX',56.59,0
    yield 9,11,'3.7.2',('Дополнительное обслуживание в ЗПК в случае задержки рейса / '
                        'Additional service in Business lounge in case of flight delay'),'долларов США/пасс/час / USD per PAX per hour',19.51,0


def verify(root,airport=False,foreign=False):
    digest=TERMINAL_862 if foreign else AIRPORT_532 if airport else TERMINAL_771
    folder=root/'VVO'
    if hashlib.sha256((folder/(digest+'.pdf')).read_bytes()).hexdigest()!=digest:
        raise ValueError('Wrong PDF')
    manifest=read_manifest(json.loads((folder/(digest+'.evidence.json')).read_text(encoding='utf-8')))
    with (root/'catalog.csv').open(encoding='utf-8-sig',newline='') as f:
        rows=[r for r in csv.DictReader(f,delimiter=';') if r['sha256']==digest and r['airport']=='VVO']
    refs=list(foreign_reference() if foreign else airport_reference() if airport else terminal_reference())
    hits=0
    errors={}
    for pg,idx,code,label,unit,price,marker in refs:
        matches=[r for r in rows if (r['page'],r['row'])==(str(pg),str(idx))]
        if len(matches)!=1:
            errors[code]=['missing or duplicate']
            continue
        r=matches[0]
        hits+=int(label==r['label'])
        failures=[field for field,value in [('item',code),('label',label),('currency','USD' if foreign else 'RUB')]
                  if r[field]!=value]
        # A space before a slash can be introduced by joining wrapped lines.
        # Keep labels, unit spelling, case, punctuation and all numbers literal.
        if r['unit'].replace(' /','/')!=unit.replace(' /','/'):
            failures.append('unit')
        if r['rate_raw'].replace(' ','')!=f'{price:.2f}':
            failures.append('amount')
        if row_status(r,*manifest)!='ROW_MATCH':
            failures.append('evidence')
        if foreign and (r['effective_date']!='2027-01-01' or r['vat']!='EXCLUDED'):
            failures.append('date or VAT')
        if foreign and code=='3.7.2' and r['row_note']!='Взимается за каждый час при задержке более чем на 30 минут':
            failures.append('delay condition')
        if not airport and pg==1 and ('убывающих' if idx<=8 else 'прибывающих') not in r['context']:
            failures.append('context')
        if marker and f'Сноска {marker} · стр. {13 if marker==2 else 14}.' not in r['row_note']:
            failures.append('reference')
        if not marker and r['row_note'].startswith('Сноска '):
            failures.append('spurious reference')
        if failures:
            errors[code]=failures
    print(f"VVO {'862' if foreign else '532' if airport else '771'} exact labels {hits}/{len(refs)}, all checked fields {len(refs)-len(errors)}/{len(refs)}")
    if foreign:
        # Page 7 was skipped in its entirety when the date heading was damaged.
        expected={'2.12.2':'908.10','2.13.1':'70.19','2.13.2':'106.54','2.13.3':'62.47',
                  '2.14.1':'25.84','2.14.2':'9.36','2.14.3':'55.71','2.14.4':'2.90'}
        page=[r for r in rows if r['page']=='7']
        failures=0
        for code,amount in expected.items():
            found=[r for r in page if r['item']==code]
            unit='обслуживание/ USD per service' if code in ('2.12.2','2.13.3') else 'час/ USD per hour'
            if (len(found)!=1 or found[0]['unit'].replace(' /','/')!='долларов США/'+unit or
                    found[0]['rate_raw']!=amount or found[0]['currency']!='USD' or
                    found[0]['effective_date']!='2027-01-01' or found[0]['vat']!='EXCLUDED' or
                    row_status(found[0],*manifest)!='ROW_MATCH'):
                errors[code]=['page 7 item, unit, amount, date, VAT or evidence']
                failures+=1
        if len(page)!=len(expected):
            errors['page 7']=['unexpected row count']
        print('VVO 862 page 7 units and amounts',str(len(expected)-failures)+'/8')
    return errors


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--foreign',action='store_true')
    group.add_argument('--airport',action='store_true')
    args=parser.parse_args()
    errors=verify(args.root,args.airport,args.foreign)
    for code,fields in errors.items():
        print(code,', '.join(fields))
    raise SystemExit(bool(errors))
