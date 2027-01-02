import csv, hashlib, json, re, secrets, subprocess, sys, threading, time, webbrowser
from urllib.parse import urlsplit, parse_qs
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
ROOT=Path(__file__).resolve().parent
SOURCE_FILE='sources.json'
OUTPUT_DIR='output'
LOG_FILE='collector-ui.log'
TOKEN=secrets.token_urlsafe(32)
lock=threading.Lock(); state={'running':False,'exit_code':None,'error':None,'document_action':None,'mode':None,'airport':None,'phase':None,'started_at':None}
def sources():return json.loads((ROOT/SOURCE_FILE).read_text(encoding='utf-8'))
def ocr_status():
    from ocr_support import status
    return status()
pdf_lock=threading.Lock()

def label_image(folder, digest, body, page, row, field="label"):
    """Render a recorded service or unit cell only. Coordinates come from the bound
    evidence, never from query-supplied rectangles or uploaded CSV fields."""
    import math
    import pymupdf
    from row_evidence import read_manifest
    ev=json.loads((folder/(digest+'.evidence.json')).read_text(encoding='utf-8'))
    if (page<1 or row<1 or ev.get('sha256')!=digest or read_manifest(ev)[0]!='BOUND'):
        raise ValueError('Missing OCR evidence')
    data=next(p for p in ev['pages'] if p.get('page')==page and p.get('method')=='OCR_REVIEW')
    if field not in ('label','unit'):
        raise ValueError('Unknown cell')
    box=data['rows'][row-1]['cells'][1 if field=='label' else 2]['bbox']
    if len(box)!=4 or not all(math.isfinite(x) for x in box):
        raise ValueError('Invalid cell')
    with pdf_lock, pymupdf.open(stream=body,filetype='pdf') as doc:
        src=doc[page-1]
        rect=pymupdf.Rect(box)&src.rect
        if rect.width<5 or rect.height<2:
            raise ValueError('Empty OCR crop')
        scale=min(4,1850/rect.width,800/rect.height)
        return src.get_pixmap(matrix=pymupdf.Matrix(scale,scale),clip=rect,
                              colorspace=pymupdf.csGRAY,alpha=False).tobytes('png')


def page_image(body, page):
    """Render a bounded page raster of the verified original, not executable PDF."""
    import math
    import pymupdf
    if not isinstance(page, int) or page < 1:
        raise ValueError('Invalid page')
    with pdf_lock, pymupdf.open(stream=body,filetype='pdf') as doc:
        if page>len(doc):raise ValueError('Invalid page')
        src=doc[page-1]
        rect=src.rect
        if not all(math.isfinite(v) and v>0 for v in (rect.width,rect.height)):
            raise ValueError('Invalid page geometry')
        scale=min(3,1800/rect.width,2200/rect.height)
        image=src.get_pixmap(matrix=pymupdf.Matrix(scale,scale),colorspace=pymupdf.csRGB,alpha=False)
        return image.tobytes('png'),len(doc)


def run_document(action,args):
    try:
        from document_import import install_original,process_saved
        with pdf_lock:
            result=(install_original if action=='import' else process_saved)(sources(),ROOT/OUTPUT_DIR,*args)
        with lock:state.update(exit_code=0 if result.get('candidates',0) else 3,document_action=result)
    except Exception as e:
        with lock:state.update(error=str(e),exit_code=1)
    finally:
        with lock:state.update(running=False,phase=None)
def run(mode,airport=None):
    try:
        with (ROOT/LOG_FILE).open('wb') as log:
            code=subprocess.run([sys.executable,'-m','unittest','-q'],cwd=ROOT,stdout=log,stderr=log).returncode
            if code==0:
                with lock:state.update(phase='COLLECTION' if mode in ('online','offline') else 'INDEXING')
                script='catalog_index.py' if mode=='reindex' else 'data_collector.py'
                args=['--offline','--all-versions'] if mode=='history' else ['--offline'] if mode=='offline' else []
                if mode in ('online','offline') and airport:args+=['--airport',airport]
                if SOURCE_FILE!='sources.json':args+=['--sources',str(ROOT/SOURCE_FILE),'--output',str(ROOT/OUTPUT_DIR)]
                code=subprocess.run([sys.executable,str(ROOT/script)]+args,cwd=ROOT,stdout=log,stderr=log).returncode
        with lock: state.update(exit_code=code)
    except Exception as e:
        with lock: state.update(error=str(e),exit_code=1)
    finally:
        with lock: state.update(running=False,phase=None)
class Handler(BaseHTTPRequestHandler):
    def send(self,body,kind='application/json',status=200):
        if not isinstance(body,bytes): body=json.dumps(body,ensure_ascii=False).encode()
        self.send_response(status); self.send_header('Content-Type',kind+'; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(body)
    def valid(self): return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
    def do_GET(self):
        if not self.valid(): return self.send({},status=403)
        if self.path=='/':
            try: return self.send((ROOT/'Calculator_preview.html').read_text(encoding='utf-8-sig').replace('__LOCAL_TOKEN__',TOKEN).encode('utf-8'),'text/html')
            except (OSError, UnicodeError) as e: return self.send({'error':str(e)},status=500)
        if self.path=='/api/status':
            with lock: return self.send({**state,'elapsed_seconds':int(time.monotonic()-state['started_at']) if state['running'] and state['started_at'] is not None else None})
        if self.path=='/api/results':
            with lock:
                if state['running']: return self.send({'error':'running'},status=409)
                try:
                    folder=ROOT/OUTPUT_DIR; catalog=folder/'catalog.csv'; current=folder/'candidates.csv'
                    report_file=folder/'report.json'; rpt=json.loads(report_file.read_text(encoding='utf-8-sig')) if report_file.is_file() else {}
                    latest_inputs=[p.stat().st_mtime_ns for p in (current,folder/'archive_candidates.csv') if p.is_file()]
                    fresh=catalog.is_file() and all(catalog.stat().st_mtime_ns>=t for t in latest_inputs)
                    if fresh and (folder/'catalog_report.json').is_file():rpt['catalog']=json.loads((folder/'catalog_report.json').read_text(encoding='utf-8'))
                    index=folder/'archive_index.json'
                    rpt['archive_index']=json.loads(index.read_text(encoding='utf-8')) if index.is_file() else {'versions':[]}
                    rpt['configured_sources']=sources()
                    rpt['ocr_status']=ocr_status()
                    action=folder/'document_action.json'
                    rpt['document_action']=json.loads(action.read_text(encoding='utf-8')) if action.is_file() else None
                    from data_collector import CANDIDATE_FIELDS
                    selected=catalog if fresh else current
                    contents=selected.read_text(encoding='utf-8-sig') if selected.is_file() else ';'.join(CANDIDATE_FIELDS)+'\n'
                    from vvo_review import review_state
                    rpt['vvo_ocr_reviews']=review_state(folder,contents) if fresh else []
                    return self.send({'csv':contents,'report':rpt})
                except (OSError,ValueError): return self.send({'error':'No valid results'},status=404)
        if urlsplit(self.path).path in ('/api/original','/api/label.png','/api/page.png'):
            # Serve only an inventoried, hash-verified original as an attachment, never render active HTML.
            try:
                from archive_index import saved_path
                q=parse_qs(urlsplit(self.path).query);airport=q['airport'][0];digest=q['sha'][0]
                configured={s['id'] for s in json.loads((ROOT/SOURCE_FILE).read_text(encoding='utf-8'))}
                if airport not in configured or not re.fullmatch(r'[a-f0-9]{64}',digest):raise ValueError('Invalid original')
                folder=ROOT/OUTPUT_DIR/airport
                histories=json.loads((folder/'versions.json').read_text(encoding='utf-8'))
                entry=next(e for h in histories.values() for e in h if e.get('sha256')==digest)
                path=saved_path(folder,entry); body=path.read_bytes()
                if hashlib.sha256(body).hexdigest()!=digest:raise ValueError('Original hash mismatch')
                if urlsplit(self.path).path in ('/api/label.png','/api/page.png'):
                    if path.suffix.lower()!='.pdf':raise ValueError('Not a PDF')
                    pages=None
                    if urlsplit(self.path).path=='/api/page.png':
                        body,pages=page_image(body,int(q['page'][0]))
                    else:
                        body=label_image(folder,digest,body,int(q['page'][0]),int(q['row'][0]),q.get('field',['label'])[0])
                    self.send_response(200)
                    self.send_header('Content-Type','image/png')
                    self.send_header('Content-Length',str(len(body)))
                    if pages is not None:self.send_header('X-PDF-Pages',str(pages))
                    self.send_header('Cross-Origin-Resource-Policy','same-origin')
                    self.send_header('Cache-Control','no-store')
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200);self.send_header('Content-Type','application/octet-stream')
                self.send_header('Content-Disposition',f'attachment; filename="{path.name}"')
                self.send_header('X-Content-Type-Options','nosniff');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body);return
            except (OSError,ValueError,KeyError,IndexError,TypeError,RuntimeError,StopIteration):return self.send({'error':'Original not available or integrity error'},status=404)
        self.send({},status=404)
    def do_POST(self):
        if not self.valid() or self.headers.get('X-Local-Token')!=TOKEN: return self.send({},status=403)
        path=urlsplit(self.path).path
        if path=='/api/vvo-review':
            from vvo_review import save_review
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=4096:raise ValueError('Некорректный размер запроса')
                request=json.loads(self.rfile.read(length))
                with lock:
                    if state['running']:return self.send({'error':'Обработка уже выполняется'},status=409)
                    save_review(ROOT/OUTPUT_DIR,request)
                return self.send({'saved':True})
            except (OSError,ValueError,TypeError) as e:
                return self.send({'error':str(e)},status=400)
        if path in ('/api/import','/api/replay'):
            from document_import import get_source,validate_upload
            from data_collector import LIMIT
            try:
                q=parse_qs(urlsplit(self.path).query,keep_blank_values=True);airport=q['airport'][0];src=get_source(sources(),airport)
                if path=='/api/import':
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=LIMIT:raise ValueError('Файл пуст или больше 20 МБ')
                    body=self.rfile.read(length)
                    if len(body)!=length:raise ValueError('Файл получен не полностью')
                    url=q.get('url',[''])[0];name=q['name'][0];validate_upload(src,url,name,body)
                    args=(airport,url,name,body)
                else:
                    digest=q['sha'][0]
                    if not re.fullmatch(r'[a-f0-9]{64}',digest):raise ValueError('Недопустимый SHA-256')
                    args=(airport,digest)
            except Exception as e:return self.send({'error':str(e)},status=400)
            with lock:
                if state['running']:return self.send({'error':'Обработка уже выполняется'},status=409)
                state.update(running=True,exit_code=None,error=None,document_action=None,mode=path.rsplit('/',1)[1],airport=airport,phase='DOCUMENT',started_at=time.monotonic())
            threading.Thread(target=run_document,args=(path.rsplit('/',1)[1],args),daemon=True).start()
            return self.send({'started':True},status=202)
        if path not in ('/api/run/online','/api/run/offline','/api/run/reindex','/api/run/history'): return self.send({},status=404)
        airport=parse_qs(urlsplit(self.path).query).get('airport',[None])[0]
        if airport and (path not in ('/api/run/online','/api/run/offline') or airport not in {s['id'] for s in sources()}):
            return self.send({'error':'Неизвестный аэропорт или неверный режим'},status=400)
        with lock:
            if state['running']: return self.send({'error':'running'},status=409)
            state.update(running=True,exit_code=None,error=None,document_action=None,mode=path.rsplit('/',1)[1],airport=airport,phase='TESTS',started_at=time.monotonic())
        threading.Thread(target=run,args=(path.rsplit('/',1)[1],airport),daemon=True).start(); self.send({'started':True},status=202)
if __name__=='__main__':
    if '--international' in sys.argv:
        SOURCE_FILE='sources_international.json';OUTPUT_DIR='output_international';LOG_FILE='collector-international.log'
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler); url=f'http://127.0.0.1:{server.server_port}/'; print(url,flush=True); webbrowser.open(url); server.serve_forever()
