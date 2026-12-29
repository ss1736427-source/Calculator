"""Review-only normalization; hints never authorize calculation."""
import re
from datetime import date

def enrich(row, as_of=None):
    r=dict(row); as_of=as_of or date.today()
    label=r.get('label','').lower().replace('ё','е')
    context=r.get('context','').lower().replace('ё','е')
    rules={'LANDING':r'взлет[а-я]*[-– /]+посад', 'PARKING':r'стоянк', 'SECURITY':r'авиационн\w* безопасност|транспортн\w* безопасност', 'TERMINAL':r'аэровокзал', 'PASSENGER_HANDLING':r'обслуживан\w* пассажир'}
    matches=[k for k,v in rules.items() if re.search(v,label)]
    if not matches: matches=[k for k,v in rules.items() if re.search(v,context)]
    unit=r.get('unit','').lower().replace('.','').replace(' ','')
    units={'MTOW_TONNE':r'мвм|максимальн.*взлет', 'PASSENGER':r'пасс', 'HOUR':r'час', 'PERCENT':r'%', 'AIRCRAFT':r'^вс$|воздушноесудно'}
    um=[k for k,v in units.items() if re.search(v,unit)]
    if r.get('extraction_method')=='OCR_GRID':
        if not um and re.search(r'[mм][bв][mм]$',unit):um=['MTOW_TONNE']
        if not um and unit=='py6/nacc':um=['PASSENGER']
        if 'PERCENT' in um:um=['PERCENT']
    d=r.get('effective_date','UNKNOWN'); basis='ROW_EXPLICIT'
    if d=='UNKNOWN': d=r.get('document_effective_hint','UNKNOWN'); basis='DOCUMENT_HINT'
    try: state='FUTURE' if date.fromisoformat(d)>as_of else 'START_REACHED_END_UNKNOWN'
    except (ValueError,TypeError): d='UNKNOWN'; basis='UNKNOWN'; state='UNKNOWN'
    r.update(service_code_hint=matches[0] if len(matches)==1 else 'UNKNOWN',unit_code_hint=um[0] if len(um)==1 else 'UNKNOWN',date_candidate=d,date_basis=basis,date_state=state)
    return r
