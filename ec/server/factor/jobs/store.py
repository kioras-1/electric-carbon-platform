"""Separate transactional job database; immutable inputs/events/stage snapshots."""
from contextlib import contextmanager
from datetime import datetime,timezone
import json
from pathlib import Path
import re
import sqlite3
import uuid
from factor.knowledge.generator import canonical,digest

TERMINAL={'succeeded','failed','cancelled'}
STATES=TERMINAL|{'queued','running','interrupted'}
APP_ID=0x43464A31

def now():return datetime.now(timezone.utc).isoformat()
class JobError(ValueError):
    def __init__(self,code,message,status=400):super().__init__(message);self.code=code;self.status=status

class JobStore:
    def __init__(self,path):self.path=Path(path)
    @contextmanager
    def connect(self,write=False):
        if write:db=sqlite3.connect(str(self.path),timeout=10,isolation_level=None)
        else:db=sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=10,isolation_level=None)
        db.row_factory=sqlite3.Row;db.execute('PRAGMA foreign_keys=ON')
        try:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            if write:db.commit()
        except BaseException:
            if write:db.rollback()
            raise
        finally:db.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(str(self.path),timeout=10)
        try:
            tables=db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if tables and (db.execute('PRAGMA application_id').fetchone()[0]!=APP_ID or db.execute('PRAGMA user_version').fetchone()[0]!=1):
                raise JobError('JOB_DATABASE_INCOMPATIBLE','已有文件不是本模块任务数据库，未覆盖',503)
            db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA synchronous=FULL')
            db.executescript('''
CREATE TABLE IF NOT EXISTS inputs(id TEXT PRIMARY KEY,payload TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,state TEXT NOT NULL,query_json TEXT NOT NULL,input_id TEXT NOT NULL,
 created_at TEXT NOT NULL,updated_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,attempt INTEGER NOT NULL DEFAULT 0,
 recovery_count INTEGER NOT NULL DEFAULT 0,worker_id TEXT,cancel_requested INTEGER NOT NULL DEFAULT 0,stage TEXT NOT NULL,
 error_json TEXT,summary_json TEXT,idempotency_key TEXT,UNIQUE(owner_id,idempotency_key),FOREIGN KEY(input_id) REFERENCES inputs(id));
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT NOT NULL,attempt INTEGER NOT NULL,
 state TEXT NOT NULL,stage TEXT NOT NULL,message TEXT NOT NULL,created_at TEXT NOT NULL,details_json TEXT NOT NULL,
 FOREIGN KEY(run_id) REFERENCES runs(id));
CREATE TABLE IF NOT EXISTS artifacts(run_id TEXT NOT NULL,attempt INTEGER NOT NULL,stage TEXT NOT NULL,payload TEXT NOT NULL,
 sha256 TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(run_id,attempt,stage),FOREIGN KEY(run_id) REFERENCES runs(id));
CREATE INDEX IF NOT EXISTS runs_owner_idx ON runs(owner_id,created_at);
CREATE INDEX IF NOT EXISTS runs_queue_idx ON runs(state,created_at);
CREATE INDEX IF NOT EXISTS events_run_idx ON events(run_id,id);
''')
            for table in ('inputs','events','artifacts'):
                for action in ('UPDATE','DELETE'):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable job evidence'); END")
            db.execute(f'PRAGMA application_id={APP_ID}');db.execute('PRAGMA user_version=1');db.commit()
        finally:db.close()

    def event(self,db,row,message,details=None):
        db.execute('INSERT INTO events(run_id,attempt,state,stage,message,created_at,details_json) VALUES(?,?,?,?,?,?,?)',
            (row['id'],row['attempt'],row['state'],row['stage'],message,now(),canonical(details or {})))

    def row(self,db,run_id,owner=None,admin=False):
        if not isinstance(run_id,str) or not re.fullmatch(r'run-[0-9a-f]{32}',run_id):raise KeyError('任务不存在')
        row=db.execute('SELECT * FROM runs WHERE id=?',(run_id,)).fetchone()
        if row is None or owner is not None and not admin and row['owner_id']!=owner:raise KeyError('任务不存在')
        return dict(row)

    def public(self,row):
        result={k:v for k,v in row.items() if k not in ('query_json','error_json','summary_json','idempotency_key','worker_id')}
        result.update(query=json.loads(row['query_json']),error=json.loads(row['error_json']) if row['error_json'] else None,
            summary=json.loads(row['summary_json']) if row['summary_json'] else None,cancel_requested=bool(row['cancel_requested']))
        return result

    def by_key(self,owner,key,query):
        if not key or not self.path.exists():return None
        with self.connect() as db:
            row=db.execute('SELECT * FROM runs WHERE owner_id=? AND idempotency_key=?',(owner,key)).fetchone()
        if row is None:return None
        if json.loads(row['query_json'])!=query:raise JobError('IDEMPOTENCY_CONFLICT','同一幂等键已用于其他查询',409)
        return self.public(dict(row))

    def create(self,owner,query,snapshot,key=None):
        with self.connect(True) as db:
            if key:
                old=db.execute('SELECT * FROM runs WHERE owner_id=? AND idempotency_key=?',(owner,key)).fetchone()
                if old:
                    if json.loads(old['query_json'])!=query:raise JobError('IDEMPOTENCY_CONFLICT','同一幂等键已用于其他查询',409)
                    return self.public(dict(old)),False
            sid=digest(snapshot);existing=db.execute('SELECT payload FROM inputs WHERE id=?',(sid,)).fetchone()
            if existing and existing['payload']!=canonical(snapshot):raise JobError('SNAPSHOT_MISMATCH','输入快照摘要冲突',503)
            if not existing:db.execute('INSERT INTO inputs VALUES(?,?,?)',(sid,canonical(snapshot),now()))
            run_id='run-'+uuid.uuid4().hex;t=now()
            db.execute('INSERT INTO runs(id,owner_id,state,query_json,input_id,created_at,updated_at,stage,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?)',
                (run_id,owner,'queued',canonical(query),sid,t,t,'queued',key))
            row=self.row(db,run_id);self.event(db,row,'任务已排队，输入版本已固定')
            return self.public(row),True

    def recover(self):
        with self.connect(True) as db:
            rows=db.execute("SELECT * FROM runs WHERE state IN ('running','interrupted') ORDER BY created_at,id").fetchall()
            for original in rows:
                row=dict(original)
                if row['state']=='running':
                    db.execute("UPDATE runs SET state='interrupted',stage='interrupted',worker_id=NULL,updated_at=? WHERE id=?",(now(),row['id']))
                    row=self.row(db,row['id']);self.event(db,row,'上次进程中断，保留旧尝试快照')
                if row['cancel_requested']:
                    state,stage,error='cancelled','cancelled',None
                elif row['recovery_count']>=3:
                    state,stage,error='failed','failed',dict(code='RECOVERY_LIMIT',message='自动恢复已达3次，请检查环境后重新提交')
                else:state,stage,error='queued','queued',None
                db.execute('UPDATE runs SET state=?,stage=?,worker_id=NULL,updated_at=?,finished_at=?,recovery_count=recovery_count+1,error_json=? WHERE id=?',
                    (state,stage,now(),now() if state in TERMINAL else None,canonical(error) if error else None,row['id']))
                row=self.row(db,row['id']);self.event(db,row,'重启恢复后重新排队' if state=='queued' else '恢复后已终止',dict(recovery_count=row['recovery_count']))

    def claim(self,worker):
        with self.connect(True) as db:
            old=db.execute("SELECT id FROM runs WHERE state='queued' ORDER BY created_at,id LIMIT 1").fetchone()
            if not old:return None
            t=now();db.execute("UPDATE runs SET state='running',stage='retrieval',attempt=attempt+1,worker_id=?,started_at=?,updated_at=?,finished_at=NULL,error_json=NULL WHERE id=? AND state='queued'",(worker,t,t,old['id']))
            row=self.row(db,old['id']);self.event(db,row,'后台开始执行')
            return row

    def input(self,run_id):
        with self.connect() as db:
            row=self.row(db,run_id);entry=db.execute('SELECT payload FROM inputs WHERE id=?',(row['input_id'],)).fetchone()
        if entry is None:raise JobError('SNAPSHOT_MISMATCH','任务输入快照缺失',503)
        snapshot=json.loads(entry['payload'])
        if digest(snapshot)!=row['input_id']:raise JobError('SNAPSHOT_MISMATCH','任务输入快照摘要损坏',503)
        return snapshot

    def control(self,run_id,attempt,worker):
        with self.connect() as db:row=self.row(db,run_id)
        if row['state']!='running' or row['attempt']!=attempt or row['worker_id']!=worker:raise JobError('STALE_WORKER','当前尝试已失效',409)
        return bool(row['cancel_requested'])

    def stage(self,run_id,attempt,worker,name,payload):
        with self.connect(True) as db:
            row=self.row(db,run_id)
            if row['state']!='running' or row['attempt']!=attempt or row['worker_id']!=worker:raise JobError('STALE_WORKER','不能写入旧任务尝试',409)
            db.execute('INSERT INTO artifacts VALUES(?,?,?,?,?,?)',(run_id,attempt,name,canonical(payload),digest(payload),now()))
            db.execute('UPDATE runs SET stage=?,updated_at=? WHERE id=?',(name,now(),run_id))
            self.event(db,self.row(db,run_id),'阶段已完成',dict(stage=name,sha256=digest(payload)))

    def begin_stage(self,run_id,attempt,worker,name):
        if name not in ('retrieval','attributes','calculation'):raise ValueError('未知处理阶段')
        with self.connect(True) as db:
            row=self.row(db,run_id)
            if row['state']!='running' or row['attempt']!=attempt or row['worker_id']!=worker:raise JobError('STALE_WORKER','当前尝试已失效',409)
            db.execute('UPDATE runs SET stage=?,updated_at=? WHERE id=?',(name,now(),run_id))
            self.event(db,self.row(db,run_id),'阶段开始执行')

    def finish(self,run_id,attempt,worker,state,error=None,result=None):
        if state not in TERMINAL|{'interrupted'}:raise ValueError('非法终态')
        with self.connect(True) as db:
            row=self.row(db,run_id)
            if row['state']!='running' or row['attempt']!=attempt or row['worker_id']!=worker:raise JobError('STALE_WORKER','不能结束旧任务尝试',409)
            if row['cancel_requested']:state,error,result='cancelled',None,None
            if result is not None:
                db.execute('INSERT INTO artifacts VALUES(?,?,?,?,?,?)',(run_id,attempt,'result',canonical(result),digest(result),now()))
            summary=result.get('results') if result else None
            db.execute('UPDATE runs SET state=?,stage=?,worker_id=NULL,updated_at=?,finished_at=?,error_json=?,summary_json=? WHERE id=?',
                (state,state,now(),now() if state in TERMINAL else None,canonical(error) if error else None,canonical(summary) if summary is not None else None,run_id))
            self.event(db,self.row(db,run_id),'任务状态已持久化',dict(error=error))

    def cancel(self,run_id,owner,admin=False):
        if not self.path.exists():raise KeyError('任务不存在')
        with self.connect(True) as db:
            row=self.row(db,run_id,owner,admin)
            if row['state'] in TERMINAL:return self.public(row)
            state='cancelled' if row['state'] in ('queued','interrupted') else row['state']
            db.execute('UPDATE runs SET cancel_requested=1,state=?,stage=?,updated_at=?,finished_at=? WHERE id=?',
                (state,'cancelled' if state=='cancelled' else row['stage'],now(),now() if state=='cancelled' else None,run_id))
            row=self.row(db,run_id);self.event(db,row,'取消申请已保存；当前算子结束后停止' if state=='running' else '排队任务已取消')
            return self.public(row)

    def page(self,owner,admin=False,limit=20,offset=0,state=None):
        if type(limit)!=int or not 1<=limit<=100 or type(offset)!=int or offset<0 or state is not None and state not in STATES:raise JobError('INVALID_PAGINATION','limit为1..100，offset非负，state须为已知状态')
        if not self.path.exists():return dict(total=0,limit=limit,offset=offset,runs=[])
        where=[];params=[]
        if not admin:where.append('owner_id=?');params.append(owner)
        if state is not None:where.append('state=?');params.append(state)
        clause=' WHERE '+' AND '.join(where) if where else ''
        with self.connect() as db:
            total=db.execute('SELECT count(*) FROM runs'+clause,params).fetchone()[0]
            rows=db.execute('SELECT * FROM runs'+clause+' ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?',params+[limit,offset]).fetchall()
        return dict(total=total,limit=limit,offset=offset,runs=[self.public(dict(row)) for row in rows])

    def detail(self,run_id,owner=None,admin=False,export=False):
        if not self.path.exists():raise KeyError('任务不存在')
        with self.connect() as db:
            row=self.row(db,run_id,owner,admin);result=self.public(row)
            events=db.execute('SELECT * FROM events WHERE run_id=? ORDER BY id',(run_id,)).fetchall()
            artifacts=db.execute('SELECT * FROM artifacts WHERE run_id=? ORDER BY attempt,created_at,stage',(run_id,)).fetchall()
            result['events']=[dict(id=e['id'],attempt=e['attempt'],state=e['state'],stage=e['stage'],message=e['message'],created_at=e['created_at'],details=json.loads(e['details_json'])) for e in events]
            result['stage_snapshots']=[];result['result']=None
            for artifact in artifacts:
                payload=json.loads(artifact['payload'])
                if digest(payload)!=artifact['sha256']:raise JobError('SNAPSHOT_MISMATCH','任务阶段快照摘要损坏',503)
                entry={k:artifact[k] for k in ('attempt','stage','sha256','created_at')}
                if export:entry['payload']=payload
                result['stage_snapshots'].append(entry)
                if artifact['stage']=='result' and artifact['attempt']==row['attempt']:result['result']=payload
        if export:result['input_snapshot']=self.input(run_id)
        return result
