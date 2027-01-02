"""Independent background writer for the local tariff archive and SQLite snapshot."""
import argparse
import csv
import io
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager, redirect_stdout, redirect_stderr
from datetime import datetime
from pathlib import Path

from collector_store import Store, Busy, DAY

ROOT=Path(__file__).resolve().parent


@contextmanager
def worker_lock(folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    with (folder/'collector.lock').open('a+b') as f:
        f.seek(0,2)
        if f.tell()==0:f.write(b'0');f.flush()
        f.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            yield False;return
        try:yield True
        finally:
            f.seek(0)
            if os.name=='nt':msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(f,fcntl.LOCK_UN)


def ensure_worker(source,folder,interval=None):
    # Detached from the UI console; the OS lock rejects a duplicate start.
    with worker_lock(folder) as acquired:
        if not acquired:return False
    cmd=[sys.executable,str(ROOT/'collector_service.py'),'--serve','--sources',str(source),'--output',str(folder)]
    if interval is not None:cmd+=['--interval-hours',str(interval/3600)]
    flags=dict(creationflags=subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP) if os.name=='nt' else dict(start_new_session=True)
    subprocess.Popen(cmd,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**flags)
    return True


def read_json(path,default=None):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else default


def snapshot(source,folder,empty=False):
    from data_collector import CANDIDATE_FIELDS
    from ocr_support import status
    configured=read_json(source)
    report=read_json(folder/'report.json',{})
    report['configured_sources']=configured
    report['publication']='BLOCKED'
    report['ocr_status']=status()
    report['document_action']=read_json(folder/'document_action.json')
    catalog=folder/'catalog.csv'
    if empty:
        report.update(archive_index={'versions':[]},vvo_ocr_reviews=[])
        report.pop('catalog',None)
        return ';'.join(CANDIDATE_FIELDS)+'\n',report,0
    cat_report=read_json(folder/'catalog_report.json')
    inputs=[p for p in (folder/'candidates.csv',folder/'archive_candidates.csv') if p.is_file()]
    if not catalog.is_file() or not cat_report or not inputs or any(p.stat().st_mtime_ns>catalog.stat().st_mtime_ns for p in inputs):
        raise ValueError('Каталог не соответствует сохранённым исходным данным')
    if (folder/'catalog_report.json').stat().st_mtime_ns < catalog.stat().st_mtime_ns:
        raise ValueError('Индексация не завершена')
    contents=catalog.read_text(encoding='utf-8-sig')
    reader=csv.DictReader(io.StringIO(contents),delimiter=';')
    if not {'airport','catalog_id'}.issubset(reader.fieldnames or []):
        raise ValueError('Некорректная структура каталога')
    count=sum(1 for _ in reader)
    if cat_report.get('rows')!=count or cat_report.get('publication')!='BLOCKED':
        raise ValueError('Контроль целостности каталога не пройден')
    from vvo_review import review_state
    report['catalog']=cat_report
    report['archive_index']=read_json(folder/'archive_index.json',{'versions':[]})
    report['vvo_ocr_reviews']=review_state(folder,contents)
    return contents,report,count


def seed_attempt(source,folder):
    try:
        r=read_json(folder/'report.json',{})
        if r.get('mode')=='ONLINE' and {s['id'] for s in read_json(source)}=={s['airport'] for s in r['sources']}:
            return min(time.time(),datetime.fromisoformat(r['created_at'].replace('Z','+00:00')).timestamp())
    except (OSError,ValueError,KeyError,TypeError):pass
    return None


def bootstrap(store,source,folder):
    if store.results() is not None:return
    if any((folder/n).is_file() for n in ('candidates.csv','archive_candidates.csv')):
        try:
            result=snapshot(source,folder)
        except (OSError,ValueError):
            from catalog_index import reindex
            reindex(folder,read_json(source))
            result=snapshot(source,folder)
    else:result=snapshot(source,folder,empty=True)
    store.bootstrap(result)


def command_args(mode,airport,source,folder,extra=()):
    args=['--sources',str(source),'--output',str(folder)]
    if mode in ('offline','history'):args+=['--offline']
    if mode=='history':args+=['--all-versions']
    if airport:args+=['--airport',airport]
    return args+list(extra)


def process_pending(store,source,folder,check=None):
    claimed=store.claim()
    if claimed is None:return False
    job,body=claimed
    mode=job['mode'];airport=job['airport'];action=None
    try:
        if mode in ('online','offline','history','reindex'):
            if check:
                store.phase('TESTS');check()
            store.phase('INDEXING' if mode=='reindex' else 'COLLECTION')
            if mode=='reindex':
                from catalog_index import reindex
                reindex(folder,read_json(source));code=0
            else:
                from data_collector import main
                code=main(command_args(mode,airport,source,folder,job['args']))
        elif mode in ('import','replay'):
            if check:store.phase('TESTS');check()
            store.phase('DOCUMENT')
            from document_import import install_original,process_saved
            if mode=='import':
                action=install_original(read_json(source),folder,airport,*job['args'],body)
            else:action=process_saved(read_json(source),folder,airport,*job['args'])
            code=0 if action.get('candidates',0) else 3
        elif mode=='review':
            if check:store.phase('TESTS');check()
            store.phase('DOCUMENT')
            from vvo_review import save_review
            save_review(folder,job['args'][0]);code=0
        else:raise ValueError('Unknown job')
        if code not in (0,2,3):raise RuntimeError('Collector exit code '+str(code))
        store.finish(code,action=action,result=snapshot(source,folder))
    except (Exception,SystemExit) as e:
        store.finish(1,error=str(e),action=action)
    return True


def serve(source,folder,interval):
    with worker_lock(folder) as acquired:
        if not acquired:return
        store=Store(folder);store.recover()
        store.configure(interval)
        log=folder/'collector-service.log'
        tested=False
        def check():
            nonlocal tested
            if tested:return
            # Dependency installation and OCR preparation belong to the writer,
            # never the browser launch. Existing environments skip the install.
            modules='pymupdf, numpy, PIL, defusedxml, openpyxl, xlrd, docx, odf, lxml.html'
            if os.name=='nt':modules+=', truststore'
            if subprocess.run([sys.executable,'-c','import '+modules],cwd=ROOT,stdout=out,stderr=out).returncode:
                if subprocess.run([sys.executable,'-m','pip','install','-r',str(ROOT/'requirements.txt')],cwd=ROOT,stdout=out,stderr=out).returncode:
                    raise RuntimeError('Не установлены зависимости сборщика · collector-service.log')
            subprocess.run([sys.executable,str(ROOT/'ocr_support.py')],cwd=ROOT,stdout=out,stderr=out)
            if subprocess.run([sys.executable,'-m','unittest','-q'],cwd=ROOT,stdout=out,stderr=out).returncode:
                raise RuntimeError('Самопроверка не пройдена · collector-service.log')
            tested=True
            if store.results() is None:bootstrap(store,source,folder)
        initialized=False
        while True:
            with log.open('a',encoding='utf-8',errors='replace') as out,redirect_stdout(out),redirect_stderr(out):
                if not initialized:
                    try:
                        migrated=store.results() is None
                        bootstrap(store,source,folder)
                        if migrated and store.status()['snapshot_rows']>0:
                            store.seed(seed_attempt(source,folder))
                    except Exception as e:print('Bootstrap:',e,flush=True)
                    initialized=True
                s=store.status()
                if s['stop_requested'] and not s['running']:return
                if not s['running'] and time.time()>=s['next_update_at']:
                    try:store.enqueue('online',trigger='scheduled')
                    except Busy:pass
                process_pending(store,source,folder,check)
            time.sleep(2)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--sources',type=Path);p.add_argument('--output',type=Path)
    p.add_argument('--international',action='store_true')
    p.add_argument('--interval-hours',type=float)
    p.add_argument('--serve',action='store_true');p.add_argument('--stop',action='store_true')
    p.add_argument('--request',choices=['online','offline','history','reindex'])
    p.add_argument('--airport');p.add_argument('--all-versions',action='store_true')
    p.add_argument('--workers',type=int,choices=range(1,5));p.add_argument('--ocr',action=argparse.BooleanOptionalAction,default=None)
    p.add_argument('--tessdata');p.add_argument('--wait',action='store_true')
    args=p.parse_args()
    source=(args.sources or ROOT/('sources_international.json' if args.international else 'sources.json')).resolve()
    folder=(args.output or ROOT/('output_international' if args.international else 'output')).resolve()
    store=Store(folder)
    interval=store.status()['interval_seconds'] if args.interval_hours is None else args.interval_hours*3600
    if not 60<=interval<=365*DAY:p.error('interval must be between 1 minute and 365 days')
    if args.stop:store.stop();return 0
    if args.serve:serve(source,folder,interval);return 0
    if args.interval_hours is not None:store.set_interval(interval)
    if args.request:
        mode='history' if args.all_versions and args.request=='offline' else args.request
        airport=args.airport.upper() if args.airport else None
        if airport and (mode not in ('online','offline','history') or airport not in {s['id'] for s in read_json(source)}):p.error('Unknown airport or mode')
        extra=[]
        if args.workers:extra+=['--workers',str(args.workers)]
        if args.ocr is not None:extra+=['--ocr' if args.ocr else '--no-ocr']
        if args.tessdata:extra+=['--tessdata',args.tessdata]
        try:job_id=store.enqueue(mode,airport,extra)
        except Busy:print('Collector already working');return 1
    ensure_worker(source,folder,interval)
    print('Background collector started; database:',store.path)
    if args.request and args.wait:
        while True:
            s=store.status()
            if s['job_id']!=job_id:return 1
            if not s['running']:print(s['error'] or 'Completed');return s['exit_code'] or 0
            time.sleep(2)
    return 0

if __name__=='__main__':sys.exit(main())
