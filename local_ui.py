import csv, json, secrets, subprocess, sys, threading, webbrowser
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
ROOT=Path(__file__).resolve().parent
TOKEN=secrets.token_urlsafe(32)
lock=threading.Lock(); state={'running':False,'exit_code':None,'error':None}
def run(mode):
    try:
        with (ROOT/'collector-ui.log').open('wb') as log:
            code=subprocess.run([sys.executable,'-m','unittest','-q'],cwd=ROOT,stdout=log,stderr=log).returncode
            if code==0:
                script='catalog_index.py' if mode=='reindex' else 'data_collector.py'
                args=['--offline'] if mode=='offline' else []
                code=subprocess.run([sys.executable,str(ROOT/script)]+args,cwd=ROOT,stdout=log,stderr=log).returncode
        with lock: state.update(exit_code=code)
    except Exception as e:
        with lock: state.update(error=str(e))
    finally:
        with lock: state.update(running=False)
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
            with lock: return self.send(dict(state))
        if self.path=='/api/results':
            with lock:
                if state['running']: return self.send({'error':'running'},status=409)
                try:
                    folder=ROOT/'output'; catalog=folder/'catalog.csv'; current=folder/'candidates.csv'
                    report_file=folder/'report.json'; rpt=json.loads(report_file.read_text(encoding='utf-8-sig')) if report_file.is_file() else {}
                    latest_inputs=[p.stat().st_mtime_ns for p in (current,folder/'archive_candidates.csv') if p.is_file()]
                    fresh=catalog.is_file() and all(catalog.stat().st_mtime_ns>=t for t in latest_inputs)
                    if fresh and (folder/'catalog_report.json').is_file():rpt['catalog']=json.loads((folder/'catalog_report.json').read_text(encoding='utf-8'))
                    return self.send({'csv':(catalog if fresh else current).read_text(encoding='utf-8-sig'),'report':rpt})
                except (OSError,ValueError): return self.send({'error':'No valid results'},status=404)
        self.send({},status=404)
    def do_POST(self):
        if not self.valid() or self.headers.get('X-Local-Token')!=TOKEN: return self.send({},status=403)
        if self.path not in ('/api/run/online','/api/run/offline','/api/run/reindex'): return self.send({},status=404)
        with lock:
            if state['running']: return self.send({'error':'running'},status=409)
            state.update(running=True,exit_code=None,error=None)
        threading.Thread(target=run,args=(self.path.rsplit('/',1)[1],),daemon=True).start(); self.send({'started':True},status=202)
if __name__=='__main__':
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler); url=f'http://127.0.0.1:{server.server_port}/'; print(url,flush=True); webbrowser.open(url); server.serve_forever()
