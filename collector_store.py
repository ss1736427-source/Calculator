"""Persistent control plane. No collector/OCR dependencies in the read path."""
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

DAY = 86400
INTERRUPTED = "Сборщик был остановлен · сохранён предыдущий снимок"
INITIAL = dict(running=False, exit_code=None, error=None, document_action=None,
               mode=None, airport=None, phase=None, started_at=None,
               last_attempt=None, last_success=None, last_online_code=None, last_online_error=None, interval_seconds=DAY,
               stop_requested=False, job_id=0, trigger=None, recovery_attempts=0,
               interrupted_phase=None, interrupted_at=None)


class Busy(RuntimeError):
    pass


class Store:
    def __init__(self, folder):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / 'calculator.sqlite3'
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS control (id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL, payload BLOB)')
            db.execute('CREATE TABLE IF NOT EXISTS snapshot (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, published REAL NOT NULL, row_count INTEGER NOT NULL, csv TEXT NOT NULL, report TEXT NOT NULL)')
            db.execute('INSERT OR IGNORE INTO control VALUES (1, ?, NULL)', (json.dumps(INITIAL),))

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _state(db):
        return {**INITIAL, **json.loads(db.execute('SELECT state FROM control WHERE id=1').fetchone()[0])}

    @staticmethod
    def _save(db, s):
        db.execute('UPDATE control SET state=? WHERE id=1', (json.dumps(s, ensure_ascii=False),))

    def status(self, now=None):
        now = time.time() if now is None else now
        with self.connect() as db:
            db.execute('BEGIN')
            s = self._state(db)
            snap = db.execute('SELECT revision,published,row_count FROM snapshot WHERE id=1').fetchone()
        s.update(snapshot_revision=snap[0] if snap else None,
                 snapshot_at=snap[1] if snap else None,
                 snapshot_rows=snap[2] if snap else 0,
                 next_update_at=(s['last_attempt']+s['interval_seconds']) if s['last_attempt'] is not None else now,
                 elapsed_seconds=max(0,int(now-s['started_at'])) if s['running'] and s['started_at'] is not None else None)
        return s

    def results(self):
        with self.connect() as db:
            snap = db.execute('SELECT revision,published,csv,report FROM snapshot WHERE id=1').fetchone()
        if snap is None:
            return None
        return dict(revision=snap[0], published_at=snap[1], csv=snap[2], report=json.loads(snap[3]))

    def configure(self, interval, seed=None):
        with self.connect(True) as db:
            s = self._state(db)
            s['interval_seconds'] = interval
            if s['last_attempt'] is None and seed is not None:
                s['last_attempt'] = seed
            s['stop_requested'] = False
            self._save(db,s)

    def seed(self, attempt):
        if attempt is None:return
        with self.connect(True) as db:
            s=self._state(db)
            if s['last_attempt'] is None:s['last_attempt']=attempt;self._save(db,s)

    def set_interval(self, interval):
        with self.connect(True) as db:
            s=self._state(db);s['interval_seconds']=interval;self._save(db,s)

    def enqueue(self, mode, airport=None, args=None, body=None, trigger='manual', now=None):
        now = time.time() if now is None else now
        with self.connect(True) as db:
            s = self._state(db)
            if s['running']:
                raise Busy('Обработка уже выполняется')
            if trigger == 'scheduled' and (s['stop_requested'] or
                (s['last_attempt'] is not None and now < s['last_attempt']+s['interval_seconds'])):
                return None
            s.update(running=True, exit_code=None, error=None, document_action=None,
                     mode=mode, airport=airport, phase='QUEUED', started_at=now,
                     job_id=s['job_id']+1, trigger=trigger, args=args or [], recovery_attempts=0)
            if trigger=='manual':s['stop_requested']=False
            self._save(db,s)
            db.execute('UPDATE control SET payload=? WHERE id=1',(body,))
            return s['job_id']

    def claim(self, now=None):
        now = time.time() if now is None else now
        with self.connect(True) as db:
            s = self._state(db)
            if s['phase'] != 'QUEUED' or not s['running']:
                return None
            body = db.execute('SELECT payload FROM control WHERE id=1').fetchone()[0]
            s.update(phase='STARTING', started_at=now)
            if s['mode']=='online' and not s['airport']:
                s.update(last_attempt=now,last_online_code=None,last_online_error=None)
            self._save(db,s)
            return s,body

    def phase(self, phase):
        with self.connect(True) as db:
            s=self._state(db);s['phase']=phase;self._save(db,s)

    @staticmethod
    def _publish(db, result, now):
        contents,report,count=result
        old=db.execute('SELECT revision,row_count FROM snapshot WHERE id=1').fetchone()
        if old and old[1]>0 and count==0:
            raise ValueError('Пустой каталог не заменяет сохранённые данные')
        db.execute('INSERT OR REPLACE INTO snapshot VALUES(1,?,?,?,?,?)',
                   ((old[0] if old else 0)+1,now,count,contents,json.dumps(report,ensure_ascii=False)))

    def bootstrap(self,result):
        with self.connect(True) as db:
            if not db.execute('SELECT 1 FROM snapshot WHERE id=1').fetchone():
                self._publish(db,result,time.time())

    def finish(self, code, error=None, action=None, result=None):
        with self.connect(True) as db:
            s=self._state(db)
            if result is not None:
                self._publish(db,result,time.time())
            if s['mode']=='online' and not s['airport']:
                s.update(last_online_code=code,last_online_error=error)
                if code==0 and result is not None:s['last_success']=time.time()
            s.update(running=False, phase=None, exit_code=code,error=error,document_action=action)
            s.pop('args',None)
            self._save(db,s)
            db.execute('UPDATE control SET payload=NULL WHERE id=1')

    def recover(self):
        # Only the holder of the OS worker lock may recover an interrupted job.
        # ONLINE is replayable: saved documents and extraction caches are reused.
        # Retry once, not indefinitely after a persistent native crash.
        with self.connect(True) as db:
            s=self._state(db)
            active=s['running'] and s['phase']!='QUEUED'
            legacy=(not s['running'] and s['exit_code']==1 and s['error']==INTERRUPTED
                    and s['recovery_attempts']==0)
            if not (active or legacy):return
            if active:
                s.update(interrupted_phase=s['phase'],interrupted_at=time.time())
            if s['mode']=='online' and (legacy or not s['stop_requested']) and s['recovery_attempts']==0:
                s.update(running=True,phase='QUEUED',started_at=time.time(),
                         exit_code=None,error=None,recovery_attempts=1,
                         args=s.get('args',[]))
                if legacy:s['job_id']+=1
                self._save(db,s)
                return
            if active:
                if s['stop_requested']:s['recovery_attempts']=1
                s.update(running=False,phase=None,exit_code=1,error=INTERRUPTED)
                if s['mode']=='online' and not s['airport']:
                    s.update(last_online_code=1,last_online_error=s['error'])
                s.pop('args',None);self._save(db,s)
                db.execute('UPDATE control SET payload=NULL WHERE id=1')

    def stop(self):
        with self.connect(True) as db:
            s=self._state(db);s['stop_requested']=True;self._save(db,s)
