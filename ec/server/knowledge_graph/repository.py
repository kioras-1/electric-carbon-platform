"""One local draft authority, immutable source blobs and append-only draft revisions."""
from pathlib import Path
from datetime import datetime,timezone
import contextlib,hashlib,json,os,re,sqlite3,uuid

def dumps(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(raw):return hashlib.sha256(raw).hexdigest()
def now():return datetime.now(timezone.utc).isoformat()
class KnowledgeError(ValueError):
    def __init__(self,code,message,status=400):super().__init__(message);self.code=code;self.status=status

class DraftRepository:
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.path=self.root/'authority.sqlite3';self.blobs=self.root/'blobs';self.blobs.mkdir(exist_ok=True)
        with self.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS source_blobs(sha256 TEXT PRIMARY KEY,byte_size INTEGER NOT NULL,relative_path TEXT NOT NULL UNIQUE,source_manifest TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS source_handles(source_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,sha256 TEXT NOT NULL REFERENCES source_blobs(sha256),filename TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS drafts(draft_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,revision INTEGER NOT NULL,payload_json TEXT NOT NULL,source_manifest_sha TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'editing',deleted INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS draft_revisions(draft_id TEXT NOT NULL,revision INTEGER NOT NULL,actor_id TEXT NOT NULL,payload_json TEXT NOT NULL,operation TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(draft_id,revision));
            CREATE TABLE IF NOT EXISTS extraction_runs(run_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,report_json TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS business_results(run_id TEXT PRIMARY KEY,draft_id TEXT NOT NULL REFERENCES drafts(draft_id),draft_revision INTEGER NOT NULL,owner_id TEXT NOT NULL,payload_sha TEXT NOT NULL,result_json TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS audit_events(sequence INTEGER PRIMARY KEY AUTOINCREMENT,actor_id TEXT NOT NULL,operation TEXT NOT NULL,reason TEXT NOT NULL,expected_revision INTEGER,result_revision INTEGER,payload_json TEXT NOT NULL);
            CREATE TRIGGER IF NOT EXISTS immutable_source_update BEFORE UPDATE ON source_blobs BEGIN SELECT RAISE(ABORT,'source is immutable'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_source_delete BEFORE DELETE ON source_blobs BEGIN SELECT RAISE(ABORT,'source is immutable'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_history_update BEFORE UPDATE ON draft_revisions BEGIN SELECT RAISE(ABORT,'history is immutable'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_history_delete BEFORE DELETE ON draft_revisions BEGIN SELECT RAISE(ABORT,'history is immutable'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_business_update BEFORE UPDATE ON business_results BEGIN SELECT RAISE(ABORT,'business snapshot is immutable'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_business_delete BEFORE DELETE ON business_results BEGIN SELECT RAISE(ABORT,'business snapshot is immutable'); END;
            ''')
    @contextlib.contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=15);db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:yield db
        finally:db.close()
    def storage(self):
        from . import neo4j_projection
        n4j = neo4j_projection.probe_status()
        connected = bool(n4j.get('connected'))
        return {
            'backend': 'local_authority',
            'authority': 'knowledge_graph/authority.sqlite3',
            'neo4j_connected': connected,
            'neo4j_projection': n4j.get('projection', 'offline'),
            'neo4j_uri': n4j.get('uri', ''),
            'neo4j_database': n4j.get('database', 'neo4j'),
            'saved_to_neo4j': connected,
            'message': n4j.get('message') or '已保存至统一知识图谱本地草稿库（SQLite 主库）。',
        }
    def put_source(self,owner,raw,filename):
        sha=digest(raw);path=self.blobs/sha
        if path.exists():
            if digest(path.read_bytes())!=sha:raise KnowledgeError('SOURCE_CORRUPT','原文件哈希异常，停止读取。',409)
        else:
            temp=self.blobs/(sha+'.'+uuid.uuid4().hex+'.tmp')
            try:temp.write_bytes(raw);os.replace(temp,path)
            finally:
                if temp.exists():temp.unlink()
        sid='src_'+uuid.uuid4().hex
        manifest={'sha256':sha,'byte_size':len(raw),'source_kind':'document_upload','authenticity':'unverified','generated_fields_are_original_evidence':False}
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO source_blobs VALUES(?,?,?,?)',(sha,len(raw),'blobs/'+sha,dumps(manifest)))
            db.execute('INSERT INTO source_handles VALUES(?,?,?,?,?)',(sid,owner,sha,filename,now()))
        return {'source_file_id':sid,'filename':filename,'sha256':sha,'byte_size':len(raw),**manifest}
    def source(self,owner,sid):
        with self.connect() as db:
            row=db.execute('SELECT h.*,b.byte_size FROM source_handles h JOIN source_blobs b ON b.sha256=h.sha256 WHERE h.source_id=? AND h.owner_id=?',(sid,owner)).fetchone()
        if row is None:raise KnowledgeError('SOURCE_NOT_FOUND','来源文件不存在或不属于当前账号。',404)
        path=self.blobs/row['sha256']
        if not path.is_file():raise KnowledgeError('SOURCE_MISSING','来源原文件缺失，停止处理。',409)
        raw=path.read_bytes()
        if digest(raw)!=row['sha256'] or len(raw)!=row['byte_size']:raise KnowledgeError('SOURCE_CORRUPT','来源原文件哈希或长度不一致。',409)
        return raw,dict(row)
    def get(self,owner,did):
        with self.connect() as db:row=db.execute('SELECT * FROM drafts WHERE draft_id=? AND owner_id=? AND deleted=0',(did,owner)).fetchone()
        if not row:raise KnowledgeError('DRAFT_NOT_FOUND','草稿不存在或不属于当前账号。',404)
        return self._decode(row)
    def _decode(self,row):
        payload=json.loads(row['payload_json'])
        return {**payload,'id':row['draft_id'],'revision':row['revision'],'created_at':row['created_at'],'updated_at':row['updated_at'],'state':row['state'],'published':False}
    def list(self,owner):
        with self.connect() as db:rows=db.execute('SELECT * FROM drafts WHERE owner_id=? AND deleted=0 ORDER BY updated_at DESC',(owner,)).fetchall()
        return [self._decode(r) for r in rows]
    def save(self,owner,payload,did=None,expected=None,operation='save_draft',business_result=None):
        did=did or 'draft_'+uuid.uuid4().hex
        sources=payload.get('sources',[])
        for src in sources:self.source(owner,src['source_file_id'])
        serial=dumps(payload);source_sha=digest(dumps(sources).encode());stamp=now()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT * FROM drafts WHERE draft_id=?',(did,)).fetchone()
            if old:
                if old['owner_id']!=owner or old['deleted']:raise KnowledgeError('DRAFT_NOT_FOUND','草稿不存在。',404)
                if not isinstance(expected,int) or expected!=old['revision']:raise KnowledgeError('REVISION_CONFLICT','草稿已改变，请刷新后重试，未覆盖新内容。',409)
                rev=old['revision']+1
                db.execute('UPDATE drafts SET revision=?,payload_json=?,source_manifest_sha=?,updated_at=? WHERE draft_id=?',(rev,serial,source_sha,stamp,did))
            else:
                if expected is not None:raise KnowledgeError('DRAFT_NOT_FOUND','草稿不存在。',404)
                rev=1;db.execute('INSERT INTO drafts VALUES(?,?,?,?,?,?,0,?,?)',(did,owner,rev,serial,source_sha,'editing',stamp,stamp))
            db.execute('INSERT INTO draft_revisions VALUES(?,?,?,?,?,?)',(did,rev,owner,serial,operation,stamp))
            db.execute('INSERT INTO audit_events(actor_id,operation,reason,expected_revision,result_revision,payload_json) VALUES(?,?,?,?,?,?)',(owner,operation,'editable extraction draft only',expected,rev,dumps({'draft_id':did,'source_manifest_sha':source_sha})))
            if business_result is not None:
                run_id=payload['business_preparation']['run_id'];result_json=dumps(business_result)
                db.execute('INSERT INTO business_results VALUES(?,?,?,?,?,?,?)',(run_id,did,rev,owner,digest(result_json.encode()),result_json,stamp))
        return self.get(owner,did)
    def delete(self,owner,did,expected):
        self.get(owner,did)
        with self.connect() as db:
            result=db.execute('UPDATE drafts SET deleted=1,revision=revision+1,updated_at=? WHERE draft_id=? AND owner_id=? AND revision=? AND deleted=0',(now(),did,owner,expected))
            if result.rowcount!=1:raise KnowledgeError('REVISION_CONFLICT','草稿已改变，请刷新后再删除。',409)
            db.execute('INSERT INTO audit_events(actor_id,operation,reason,expected_revision,result_revision,payload_json) VALUES(?,?,?,?,?,?)',(owner,'delete_draft','soft delete; sources and revision history retained',expected,expected+1,dumps({'draft_id':did})))
    def history(self,owner,did):
        self.get(owner,did)
        with self.connect() as db:rows=db.execute('SELECT revision,operation,created_at FROM draft_revisions WHERE draft_id=? ORDER BY revision',(did,)).fetchall()
        return [dict(r) for r in rows]
    def business_result(self,owner,did,run_id=None):
        draft=self.get(owner,did)
        with self.connect() as db:
            if run_id:row=db.execute('SELECT * FROM business_results WHERE draft_id=? AND owner_id=? AND run_id=?',(did,owner,run_id)).fetchone()
            else:row=db.execute('SELECT * FROM business_results WHERE draft_id=? AND owner_id=? ORDER BY draft_revision DESC LIMIT 1',(did,owner)).fetchone()
        if row is None:raise KnowledgeError('BUSINESS_RESULT_NOT_FOUND','尚未进行业务映射与数据完善。',404)
        if digest(row['result_json'].encode())!=row['payload_sha']:raise KnowledgeError('BUSINESS_SNAPSHOT_CORRUPT','业务映射快照摘要不一致。',409)
        result=json.loads(row['result_json'])
        with self.connect() as db:
            refs=[db.execute('SELECT source_id FROM source_handles WHERE owner_id=? AND sha256=? LIMIT 1',(owner,source['sha256'])).fetchone() for source in result['canonical']['sources']]
        if any(ref is None for ref in refs):raise KnowledgeError('SOURCE_MISSING','业务快照的来源或补充规则原件缺失。',409)
        for ref in refs:self.source(owner,ref['source_id'])
        return {'run_id':row['run_id'],'draft_revision':row['draft_revision'],'stale':row['draft_revision']!=draft['revision'],'payload_sha256':row['payload_sha'],**result}
