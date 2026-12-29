"""Install a browser-downloaded original or reprocess an archived original.
No network request; an uploaded file never asserts a successful collector download.
"""
import hashlib, json, re
from pathlib import Path
from urllib.parse import urlsplit
from data_collector import (allowed, normalize_url, detect, LIMIT, now, save_json,
    CANDIDATE_FIELDS, merge_candidates, _offline_one)
from archive_index import saved_path
from catalog_index import reindex
from tariff_normalizer import enrich
from ocr_support import locate_tessdata

FORMATS={'.pdf','.xlsx','.xlsm','.xls','.docx','.ods','.odt','.csv','.tsv','.json','.xml','.html','.htm'}

def get_source(configured,airport):
    source=next((x for x in configured if x['id']==airport),None)
    if not source:raise ValueError('Неизвестный аэропорт')
    return source

def validate_upload(source,url,name,data):
    url=(url or '').strip()
    if url and not allowed(url,source['hosts']):raise ValueError('Укажите HTTPS-ссылку на официальный источник выбранного аэропорта')
    if not data or len(data)>LIMIT:raise ValueError('Файл пуст или больше 20 МБ')
    name=Path(str(name).replace('\\','/')).name
    if not name or len(name)>240 or any(ord(c)<32 for c in name):raise ValueError('Недопустимое имя файла')
    suffix=Path(name).suffix.lower()
    if suffix not in FORMATS:raise ValueError('Формат файла не поддерживается')
    fmt=detect(data,name)
    expected={'.xlsm':'.xlsx','.htm':'.html'}.get(suffix,suffix)
    if fmt!=expected:raise ValueError('Содержимое не соответствует формату файла; скачайте оригинал, а не страницу ошибки')
    return normalize_url(url) if url else '',name,fmt

def journal_for(folder):
    journal=folder/'versions.json'
    return journal,json.loads(journal.read_text(encoding='utf-8')) if journal.is_file() else {}

def install_original(configured,root,airport,url,name,data,ocr=True,tessdata=None):
    source=get_source(configured,airport);url,name,fmt=validate_upload(source,url,name,data)
    folder=Path(root)/airport;folder.mkdir(parents=True,exist_ok=True)
    digest=hashlib.sha256(data).hexdigest();path=folder/(digest+fmt)
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise ValueError('Ошибка целостности существующего оригинала')
    else:
        temp=path.with_suffix(path.suffix+'.tmp');temp.write_bytes(data);temp.replace(path)
    journal,history=journal_for(folder)
    # A user-supplied artifact is a separate observation, not an online URL revision.
    key='manual:'+digest+':'+hashlib.sha256(url.encode()).hexdigest()[:16]
    if not history.get(key):
        history[key]=[{'url':url,'final_url':url,'sha256':digest,'format':fmt,
                       'observed_at':now(),'acquisition':'MANUAL_IMPORT','original_name':name,'source_url_status':'DECLARED' if url else 'UNCONFIRMED'}]
        save_json(journal,history)
    result=process_saved(configured,root,airport,digest,ocr,tessdata)
    result['original_name']=name
    save_json(Path(root)/'document_action.json',result)
    return result

def process_saved(configured,root,airport,digest,ocr=True,tessdata=None):
    source=get_source(configured,airport)
    if not re.fullmatch(r'[a-f0-9]{64}',digest):raise ValueError('Недопустимый SHA-256')
    folder=Path(root)/airport
    journal,history=journal_for(folder)
    matches=[(u,e) for u,entries in history.items() for e in entries if e.get('sha256')==digest]
    if not matches:raise ValueError('Оригинал отсутствует в журнале')
    # Prefer an online observation if this exact content was collected previously.
    url,entry=min(matches,key=lambda ue: (0 if not ue[0].startswith('manual:') else 1 if ue[1].get('final_url') else 2))
    path=saved_path(folder,entry)
    rows,event=_offline_one((path,source,url,entry,folder,ocr,locate_tessdata(tessdata)))
    if event.get('state')=='ERROR':
        # Keep the original and make the extraction failure visible, even with no rows.
        save_json(folder/(digest+'.extraction.json'),{'sha256':digest,'candidates':0,'issues':[{'issue':'EXTRACTION_ERROR','detail':event.get('error','')}],'processed_at':now()})
    for r in rows:r.update(archive_only=False)
    merged=merge_candidates(Path(root)/'candidates.csv',[enrich(r) for r in rows],CANDIDATE_FIELDS)
    info=reindex(root,configured)
    result={**event,'airport':airport,'sha256':digest,'original_name':entry.get('original_name',path.name),
            'acquisition':entry.get('acquisition','ONLINE'),'source_url_status':('DECLARED' if entry.get('final_url') else 'UNCONFIRMED') if url.startswith('manual:') else 'ONLINE','catalog_rows':info['rows'],
            'retained_rows':len(merged),'completed_at':now()}
    save_json(Path(root)/'document_action.json',result)
    return result
