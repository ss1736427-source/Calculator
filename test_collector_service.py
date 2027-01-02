import json
import tempfile
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from collector_store import Store,Busy,DAY,INTERRUPTED
from collector_service import worker_lock,process_pending,seed_attempt,hidden_process_flags
import local_ui


def fixture(rate):
    return (f'airport;catalog_id;rate\nVVO;a;{rate}\n',{'publication':'BLOCKED','value':rate},1)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.folder=self.root/'output'
        self.source=self.root/'sources.json';self.source.write_text('[{"id":"VVO"}]')
        self.store=Store(self.folder)
        self.store.bootstrap(fixture(100))

    def test_http_reads_previous_snapshot_during_collection(self):
        self.store.enqueue('online')
        self.store.claim()
        with patch.object(local_ui,'ROOT',self.root):
            server=ThreadingHTTPServer(('127.0.0.1',0),local_ui.Handler)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def request(path):
                c=HTTPConnection('127.0.0.1',server.server_port,timeout=3)
                try:
                    c.request('GET',path);r=c.getresponse()
                    self.assertEqual(r.status,200);return json.loads(r.read())
                finally:c.close()
            try:
                self.assertEqual(request('/api/results')['report']['value'],100)
                self.assertTrue(request('/api/status')['running'])
                self.store.finish(0,result=fixture(200))
                self.assertEqual(request('/api/results')['report']['value'],200)
                self.assertEqual(request('/api/results')['revision'],2)
                self.assertEqual(request('/api/status')['snapshot_revision'],2)
            finally:server.shutdown();server.server_close();thread.join()

    def test_daily_schedule_persists_and_scoped_jobs_do_not_reset_it(self):
        self.store.enqueue('online',trigger='scheduled',now=1000)
        job,_=self.store.claim(now=1000)
        self.assertEqual(job['trigger'],'scheduled')
        self.store.finish(1,error='offline')
        reopened=Store(self.folder)
        self.assertEqual(reopened.status(now=2000)['next_update_at'],1000+DAY)
        self.assertIsNone(reopened.enqueue('online',trigger='scheduled',now=1000+DAY-1))
        reopened.enqueue('online','VVO',now=2000);reopened.claim(now=2000);reopened.finish(0,result=fixture(110))
        self.assertEqual(reopened.status()['last_attempt'],1000)
        self.assertIsNotNone(reopened.enqueue('online',trigger='scheduled',now=1000+DAY))

    def test_failure_interruption_and_empty_never_replace_snapshot(self):
        self.store.enqueue('online');self.store.claim()
        with self.assertRaises(ValueError):self.store.finish(0,result=('airport;catalog_id;rate\n',{},0))
        self.assertEqual(self.store.results()['revision'],1)
        self.store.recover()
        self.assertEqual(self.store.status()['phase'],'QUEUED')
        self.assertEqual(self.store.status()['recovery_attempts'],1)
        self.assertIsNotNone(self.store.claim())
        self.store.recover()
        self.assertFalse(self.store.status()['running'])
        self.assertEqual(self.store.status()['exit_code'],1)
        self.store.recover()
        self.assertFalse(self.store.status()['running'])
        self.assertEqual(self.store.results()['report']['value'],100)
        self.store.enqueue('online');self.store.claim();self.store.finish(1,error='network failed')
        self.assertEqual(self.store.results()['revision'],1)

    def test_queue_and_single_writer(self):
        self.store.enqueue('import','VVO',['','tariff.csv'],b'body')
        with self.assertRaises(Busy):Store(self.folder).enqueue('reindex')
        reopened=Store(self.folder);reopened.recover()
        job,body=reopened.claim()
        self.assertEqual((job['airport'],job['args'],body),('VVO',['','tariff.csv'],b'body'))
        self.assertIsNone(self.store.claim())
        with worker_lock(self.folder) as first:
            self.assertTrue(first)
            with worker_lock(self.folder) as duplicate:self.assertFalse(duplicate)
        with worker_lock(self.folder) as again:self.assertTrue(again)

    def test_atomic_snapshot_concurrent_readers(self):
        errors=[];done=threading.Event()
        def reader():
            try:
                store=Store(self.folder)
                while not done.is_set():
                    d=store.results()
                    self.assertIn(';'+str(d['report']['value'])+'\n',d['csv'])
            except Exception as e:errors.append(e)
        t=threading.Thread(target=reader);t.start()
        try:
            for rate in range(101,121):
                self.store.enqueue('reindex');self.store.claim();self.store.finish(0,result=fixture(rate))
        finally:done.set();t.join()
        self.assertFalse(errors,errors)

    def test_seed_only_full_online_report(self):
        r={'mode':'ONLINE','created_at':'2026-01-01T00:00:00+00:00','sources':[{'airport':'VVO'}]}
        (self.folder/'report.json').write_text(json.dumps(r))
        self.assertIsNotNone(seed_attempt(self.source,self.folder))
        r['sources']=[]
        (self.folder/'report.json').write_text(json.dumps(r))
        self.assertIsNone(seed_attempt(self.source,self.folder))

    def test_independent_worker_process_and_stop(self):
        self.store.configure(DAY,time.time())
        service=Path(__file__).resolve().with_name('collector_service.py')
        p=subprocess.Popen([sys.executable,str(service),'--serve','--sources',str(self.source),
                            '--output',str(self.folder),'--interval-hours','48'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**hidden_process_flags())
        try:
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                if self.store.status()['interval_seconds']==48*3600:break
                if p.poll() is not None:self.fail('Worker exited prematurely')
                time.sleep(.05)
            self.assertEqual(self.store.status()['interval_seconds'],48*3600)
            self.assertFalse(self.store.status()['running'])
            with worker_lock(self.folder) as acquired:self.assertFalse(acquired)
            self.assertEqual(self.store.results()['report']['value'],100)
            self.store.stop()
            self.assertEqual(p.wait(timeout=6),0)
        finally:
            if p.poll() is None:p.terminate();p.wait(timeout=5)

    def test_upgrade_recovers_dev6_interrupted_empty_snapshot_once(self):
        # The observed dev6 failure: an initial empty placeholder was published,
        # the full ONLINE job aborted, and its schedule was still in the future.
        empty=Store(self.root/'empty')
        empty.bootstrap(('airport;catalog_id;rate\n',{},0))
        empty.enqueue('online',trigger='scheduled',now=1000)
        empty.claim(now=1000)
        empty.finish(1,error=INTERRUPTED)
        self.assertEqual(empty.status(now=1005)['next_update_at'],1000+DAY)
        empty.stop() # upgrade after cleanly stopping the idle dev6 worker
        empty.recover()
        empty.configure(DAY)
        self.assertEqual(empty.status()['phase'],'QUEUED')
        self.assertEqual(empty.status()['recovery_attempts'],1)
        self.assertEqual(empty.status()['snapshot_rows'],0)
        empty.claim(now=1005)
        empty.finish(0,result=fixture(200))
        empty.recover()
        self.assertFalse(empty.status()['running'])
        self.assertEqual(empty.status()['snapshot_rows'],1)
        self.assertEqual(empty.status(now=1006)['next_update_at'],1005+DAY)

    def test_stopped_and_non_online_jobs_are_not_replayed(self):
        self.store.enqueue('online')
        self.store.claim()
        self.store.stop()
        self.store.recover()
        self.store.configure(DAY)
        self.store.recover()
        self.assertFalse(self.store.status()['running'])
        self.store.enqueue('reindex')
        self.store.claim()
        self.store.recover()
        self.assertFalse(self.store.status()['running'])
        self.assertEqual(self.store.status()['exit_code'],1)

    def test_worker_outlives_launcher(self):
        # Launch through production ensure_worker() in a short-lived separate
        # process. After that process exits, the detached worker must own its
        # lock, keep the snapshot available and stop only on an explicit request.
        self.store.configure(DAY,time.time())
        code="from collector_service import ensure_worker; from pathlib import Path; import sys; assert ensure_worker(Path(sys.argv[1]),Path(sys.argv[2]))"
        launcher=subprocess.run([sys.executable,'-c',code,str(self.source),str(self.folder)],
                                cwd=Path(__file__).resolve().parent,stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,timeout=10,**hidden_process_flags())
        self.assertEqual(launcher.returncode,0)
        deadline=time.monotonic()+10
        try:
            while time.monotonic()<deadline:
                with worker_lock(self.folder) as acquired:
                    if not acquired:break
                time.sleep(.05)
            else:self.fail('Worker did not outlive launcher')
            self.assertEqual(self.store.results()['report']['value'],100)
            # Wait for worker startup before stop to avoid the configure race.
            log=self.folder/'collector-service.log'
            deadline=time.monotonic()+5
            while time.monotonic()<deadline and 'WORKER START' not in log.read_text(encoding='utf-8',errors='replace'):
                time.sleep(.05)
            self.assertIn('WORKER START',log.read_text(encoding='utf-8',errors='replace'))
        finally:
            self.store.stop()
            deadline=time.monotonic()+8
            while time.monotonic()<deadline:
                with worker_lock(self.folder) as acquired:
                    if acquired:break
                time.sleep(.05)
            else:self.fail('Worker did not release lock after stop')

    def test_stop_persists_without_losing_queued_job(self):
        self.store.enqueue('online')
        self.store.stop()
        self.assertTrue(Store(self.folder).status()['stop_requested'])
        self.assertIsNotNone(self.store.claim())
        self.store.finish(3,result=fixture(105))
        self.assertTrue(self.store.status()['stop_requested'])


if __name__=='__main__':unittest.main()
