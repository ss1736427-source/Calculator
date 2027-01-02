import hashlib, json, re, secrets, sys, threading, time, webbrowser
from collector_store import Store, Busy
from collector_service import ensure_worker
from urllib.parse import urlsplit, parse_qs
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
ROOT=Path(__file__).resolve().parent
SOURCE_FILE='sources.json'
OUTPUT_DIR='output'
LOG_FILE='collector-ui.log'
TOKEN=secrets.token_urlsafe(32)
def sources():return json.loads((ROOT/SOURCE_FILE).read_text(encoding='utf-8'))
def store():return Store(ROOT/OUTPUT_DIR)
def empty_results():
    return {'revision':None,'published_at':None,'csv':'airport;label;rate;calculable\n',
            'report':{'configured_sources':sources(),'publication':'BLOCKED','archive_index':{'versions':[]},'vvo_ocr_reviews':[],'ocr_status':{}}}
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


class Handler(BaseHTTPRequestHandler):
    def send(self,body,kind='application/json',status=200):
        if not isinstance(body,bytes): body=json.dumps(body,ensure_ascii=False).encode()
        self.send_response(status); self.send_header('Content-Type',kind+'; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(body)
    def ensure(self,force=False):
        # Production server only. Tests may supply a separately controlled worker.
        if getattr(self.server,'worker_enabled',False) and (force or time.monotonic()-getattr(self.server,'ensure_at',0)>30):
            self.server.ensure_at=time.monotonic()
            try:ensure_worker(ROOT/SOURCE_FILE,ROOT/OUTPUT_DIR);self.server.worker_error=None
            except OSError as e:self.server.worker_error=str(e)
    def valid(self): return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
    def do_GET(self):
        if not self.valid(): return self.send({},status=403)
        if self.path=='/':
            try: return self.send((ROOT/'Calculator_preview.html').read_text(encoding='utf-8-sig').replace('__LOCAL_TOKEN__',TOKEN).encode('utf-8'),'text/html')
            except (OSError, UnicodeError) as e: return self.send({'error':str(e)},status=500)
        if self.path=='/api/status':
            s=store().status()
            if not s['stop_requested']:self.ensure()
            s['worker_error']=getattr(self.server,'worker_error',None)
            return self.send(s)
        if self.path=='/api/results':
            return self.send(store().results() or empty_results())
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
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=4096:raise ValueError('Некорректный размер запроса')
                request=json.loads(self.rfile.read(length))
                if not isinstance(request,dict):raise ValueError('Некорректный запрос')
                job_id=store().enqueue('review','VVO',[request])
                self.ensure(True);return self.send({'started':True,'job_id':job_id},status=202)
            except Busy as e:return self.send({'error':str(e)},status=409)
            except (OSError,ValueError,TypeError) as e:return self.send({'error':str(e)},status=400)
        if path in ('/api/import','/api/replay'):
            try:
                from document_import import get_source,validate_upload
                from data_collector import LIMIT
                q=parse_qs(urlsplit(self.path).query,keep_blank_values=True);airport=q['airport'][0];src=get_source(sources(),airport)
                if path=='/api/import':
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=LIMIT:raise ValueError('Файл пуст или больше 20 МБ')
                    body=self.rfile.read(length)
                    if len(body)!=length:raise ValueError('Файл получен не полностью')
                    url=q.get('url',[''])[0];name=q['name'][0];validate_upload(src,url,name,body)
                    args=[url,name]
                else:
                    digest=q['sha'][0]
                    if not re.fullmatch(r'[a-f0-9]{64}',digest):raise ValueError('Недопустимый SHA-256')
                    args=[digest];body=None
            except Exception as e:return self.send({'error':str(e)},status=400)
            try:job_id=store().enqueue(path.rsplit('/',1)[1],airport,args,body)
            except Busy as e:return self.send({'error':str(e)},status=409)
            self.ensure(True);return self.send({'started':True,'job_id':job_id},status=202)
        if path not in ('/api/run/online','/api/run/offline','/api/run/reindex','/api/run/history'): return self.send({},status=404)
        airport=parse_qs(urlsplit(self.path).query).get('airport',[None])[0]
        if airport and (path not in ('/api/run/online','/api/run/offline') or airport not in {s['id'] for s in sources()}):
            return self.send({'error':'Неизвестный аэропорт или неверный режим'},status=400)
        try:job_id=store().enqueue(path.rsplit('/',1)[1],airport)
        except Busy as e:return self.send({'error':str(e)},status=409)
        self.ensure(True);self.send({'started':True,'job_id':job_id},status=202)
if __name__=='__main__':
    if '--international' in sys.argv:
        SOURCE_FILE='sources_international.json';OUTPUT_DIR='output_international';LOG_FILE='collector-international.log'
    try:ensure_worker(ROOT/SOURCE_FILE,ROOT/OUTPUT_DIR);worker_error=None
    except OSError as e:worker_error=str(e)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.worker_enabled=True;server.worker_error=worker_error;server.ensure_at=time.monotonic(); url=f'http://127.0.0.1:{server.server_port}/'; print(url,flush=True); webbrowser.open(url); server.serve_forever()

