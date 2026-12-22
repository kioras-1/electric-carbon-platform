"""Append-only versioned graph plus normalized temporal tables in independent SQLite."""
from contextlib import contextmanager
from datetime import datetime,timezone
import json
from pathlib import Path
import sqlite3
from .generator import canonical,digest
from .validation import DataValidationError,validate_dataset

TABLES=('entities','relations','capacity_records','generation_records','fuel_records','transfer_records','external_factor_records','scenarios','sources')

class DatasetConflict(ValueError):pass

class Store:
    def __init__(self,path,contract_dir=None):
        self.path=Path(path);self.contract_dir=contract_dir

    @contextmanager
    def connect(self,write=False):
        if write:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            db=sqlite3.connect(str(self.path),timeout=10)
        else:
            db=sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=10)
        db.execute('PRAGMA foreign_keys=ON');db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()

    def initialize(self):
        with self.connect(write=True) as db:
            existing=db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if existing and db.execute('PRAGMA user_version').fetchone()[0]!=2:raise DataValidationError('已有数据库不属于本工程第二阶段格式，不覆盖')
            db.executescript('''
CREATE TABLE IF NOT EXISTS datasets(dataset_id TEXT, version INTEGER, boundary_id TEXT NOT NULL, period_start TEXT NOT NULL, period_end TEXT NOT NULL,
 digest TEXT NOT NULL, payload TEXT NOT NULL, summary TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(dataset_id,version));
CREATE TABLE IF NOT EXISTS entities(dataset_id TEXT,version INTEGER,id TEXT,kind TEXT NOT NULL,payload TEXT NOT NULL,
 PRIMARY KEY(dataset_id,version,id),FOREIGN KEY(dataset_id,version) REFERENCES datasets(dataset_id,version));
CREATE TABLE IF NOT EXISTS sources(dataset_id TEXT,version INTEGER,id TEXT,payload TEXT NOT NULL,
 PRIMARY KEY(dataset_id,version,id),FOREIGN KEY(dataset_id,version) REFERENCES datasets(dataset_id,version));
CREATE TABLE IF NOT EXISTS relations(dataset_id TEXT,version INTEGER,id TEXT,source_id TEXT,relation TEXT,target_id TEXT,payload TEXT NOT NULL,
 PRIMARY KEY(dataset_id,version,id),UNIQUE(dataset_id,version,source_id,relation,target_id),
 FOREIGN KEY(dataset_id,version,source_id) REFERENCES entities(dataset_id,version,id),FOREIGN KEY(dataset_id,version,target_id) REFERENCES entities(dataset_id,version,id));
CREATE TABLE IF NOT EXISTS capacity_records(dataset_id TEXT,version INTEGER,record_id TEXT,entity_id TEXT,time_start TEXT,time_end TEXT,min_energy_kwh REAL,max_energy_kwh REAL,payload TEXT NOT NULL,
 PRIMARY KEY(dataset_id,version,record_id),UNIQUE(dataset_id,version,entity_id,time_start),FOREIGN KEY(dataset_id,version,entity_id) REFERENCES entities(dataset_id,version,id));
CREATE TABLE IF NOT EXISTS generation_records(dataset_id TEXT,version INTEGER,record_id TEXT,unit_id TEXT,time_start TEXT,time_end TEXT,generation_kwh REAL,emission_mode TEXT,co2_kg REAL,capacity_record_id TEXT,payload TEXT NOT NULL,
 PRIMARY KEY(dataset_id,version,record_id),UNIQUE(dataset_id,version,unit_id,time_start),FOREIGN KEY(dataset_id,version,unit_id) REFERENCES entities(dataset_id,version,id),
 FOREIGN KEY(dataset_id,version,capacity_record_id) REFERENCES capacity_records(dataset_id,version,record_id));
CREATE TABLE IF NOT EXISTS fuel_records(dataset_id TEXT,version INTEGER,record_id TEXT,unit_id TEXT,time_start TEXT,time_end TEXT,fuel_id TEXT,fuel_mass_kg REAL,carbon_fraction REAL,oxidation_fraction REAL,payload TEXT NOT NULL,
 PRIMARY KEY(dataset_id,version,record_id),UNIQUE(dataset_id,version,unit_id,time_start,fuel_id),FOREIGN KEY(dataset_id,version,unit_id) REFERENCES entities(dataset_id,version,id));
CREATE TABLE IF NOT EXISTS transfer_records(dataset_id TEXT,version INTEGER,record_id TEXT,source_region_id TEXT,target_region_id TEXT,time_start TEXT,time_end TEXT,energy_kwh REAL,payload TEXT NOT NULL,
 PRIMARY KEY(dataset_id,version,record_id),UNIQUE(dataset_id,version,source_region_id,target_region_id,time_start),
 FOREIGN KEY(dataset_id,version,source_region_id) REFERENCES entities(dataset_id,version,id),FOREIGN KEY(dataset_id,version,target_region_id) REFERENCES entities(dataset_id,version,id));
CREATE TABLE IF NOT EXISTS external_factor_records(dataset_id TEXT,version INTEGER,record_id TEXT,region_id TEXT,time_start TEXT,time_end TEXT,direct_factor_kg_per_kwh REAL,payload TEXT NOT NULL,
 PRIMARY KEY(dataset_id,version,record_id),UNIQUE(dataset_id,version,region_id,time_start),FOREIGN KEY(dataset_id,version,region_id) REFERENCES entities(dataset_id,version,id));
CREATE TABLE IF NOT EXISTS scenarios(dataset_id TEXT,version INTEGER,id TEXT,time_start TEXT,time_end TEXT,payload TEXT NOT NULL,
 PRIMARY KEY(dataset_id,version,id),FOREIGN KEY(dataset_id,version) REFERENCES datasets(dataset_id,version));
CREATE INDEX IF NOT EXISTS graph_source_idx ON relations(dataset_id,version,source_id);
CREATE INDEX IF NOT EXISTS graph_target_idx ON relations(dataset_id,version,target_id);
CREATE INDEX IF NOT EXISTS generation_time_idx ON generation_records(dataset_id,version,time_start,unit_id);
CREATE INDEX IF NOT EXISTS transfer_time_idx ON transfer_records(dataset_id,version,time_start,target_region_id);
PRAGMA user_version=2;
''')
            for table in ('datasets',)+TABLES:
                for action in ('UPDATE','DELETE'):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'dataset versions are immutable'); END")

    def put(self,data):
        summary=validate_dataset(data,self.contract_dir);sha=digest(data);payload=canonical(data)
        self.initialize();did=data['dataset_id'];version=data['version'];prefix=(did,version)
        with self.connect(write=True) as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT digest FROM datasets WHERE dataset_id=? AND version=?',prefix).fetchone()
            if old:
                if old['digest']!=sha:raise DatasetConflict('同一数据集版本不可覆盖，请增加 version 或使用新 dataset_id')
                return dict(dataset_id=did,version=version,sha256=sha,created=False,summary=summary)
            db.execute('INSERT INTO datasets VALUES(?,?,?,?,?,?,?,?,?)',prefix+(data['boundary_id'],data['period_start'],data['period_end'],sha,payload,canonical(summary),datetime.now(timezone.utc).isoformat()))
            for row in data['entities']:db.execute('INSERT INTO entities VALUES(?,?,?,?,?)',prefix+(row['id'],row['kind'],canonical(row)))
            for row in data['sources']:db.execute('INSERT INTO sources VALUES(?,?,?,?)',prefix+(row['id'],canonical(row)))
            for row in data['relations']:db.execute('INSERT INTO relations VALUES(?,?,?,?,?,?,?)',prefix+(row['id'],row['source_id'],row['relation'],row['target_id'],canonical(row)))
            fields={
                'capacity_records':['record_id','entity_id','time_start','time_end','min_energy_kwh','max_energy_kwh'],
                'generation_records':['record_id','unit_id','time_start','time_end','generation_kwh','emission_mode','co2_kg','capacity_record_id'],
                'fuel_records':['record_id','unit_id','time_start','time_end','fuel_id','fuel_mass_kg','carbon_fraction','oxidation_fraction'],
                'transfer_records':['record_id','source_region_id','target_region_id','time_start','time_end','energy_kwh'],
                'external_factor_records':['record_id','region_id','time_start','time_end','direct_factor_kg_per_kwh'],
                'scenarios':['id','time_start','time_end']}
            for table,keys in fields.items():
                placeholders=','.join('?' for _ in range(len(keys)+3))
                db.executemany(f'INSERT INTO {table} VALUES({placeholders})',[prefix+tuple(row.get(k) for k in keys)+(canonical(row),) for row in data[table]])
        return dict(dataset_id=did,version=version,sha256=sha,created=True,summary=summary)

    def list(self):
        if not self.path.exists():return []
        with self.connect() as db:
            rows=db.execute('SELECT dataset_id,version,boundary_id,period_start,period_end,digest,summary FROM datasets ORDER BY dataset_id,version DESC').fetchall()
        return [dict(dataset_id=r['dataset_id'],version=r['version'],boundary_id=r['boundary_id'],period_start=r['period_start'],period_end=r['period_end'],sha256=r['digest'],source_type='simulation',summary=json.loads(r['summary'])) for r in rows]

    def get(self,dataset_id,version):
        if not self.path.exists():raise KeyError('知识图谱数据库尚未准备')
        with self.connect() as db:
            row=db.execute('SELECT payload,digest FROM datasets WHERE dataset_id=? AND version=?',(dataset_id,version)).fetchone()
        if not row:raise KeyError('数据集或版本不存在')
        data=json.loads(row['payload'])
        if digest(data)!=row['digest']:raise DataValidationError('数据库版本摘要不一致')
        return data

    def inspect_records(self,dataset_id,version,collection,limit=20,offset=0):
        if collection not in TABLES:raise ValueError('未知记录类型')
        self.get(dataset_id,version)
        if type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or offset<0:raise ValueError('limit 为 1..100，offset 为非负整数')
        with self.connect() as db:
            total=db.execute(f'SELECT COUNT(*) FROM {collection} WHERE dataset_id=? AND version=?',(dataset_id,version)).fetchone()[0]
            rows=db.execute(f'SELECT payload FROM {collection} WHERE dataset_id=? AND version=? ORDER BY rowid LIMIT ? OFFSET ?',(dataset_id,version,limit,offset)).fetchall()
        return dict(collection=collection,total=total,limit=limit,offset=offset,records=[json.loads(r['payload']) for r in rows])

    def audit_normalized(self,dataset_id,version):
        data=self.get(dataset_id,version);counts={}
        with self.connect() as db:
            for table in TABLES:
                rows=db.execute(f'SELECT payload FROM {table} WHERE dataset_id=? AND version=? ORDER BY rowid',(dataset_id,version)).fetchall()
                if [json.loads(r['payload']) for r in rows]!=data[table]:raise DataValidationError(table+' 规范化记录与版本快照不一致')
                counts[table]=len(rows)
            if db.execute('PRAGMA foreign_key_check').fetchall():raise DataValidationError('数据库外键检查失败')
            if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise DataValidationError('SQLite 完整性检查失败')
        return counts

def scope_entities(data,target_id):
    entities={e['id']:e for e in data['entities']}
    if target_id not in entities or entities[target_id]['kind'] not in ('region','plant'):raise KeyError('展示目标区域或电厂不存在')
    selected={target_id};changed=True
    while changed:
        changed=False
        for r in data['relations']:
            child=None
            if r['relation']=='BELONGS_TO' and r['target_id'] in selected:child=r['source_id']
            if r['relation']=='HAS_UNIT' and r['source_id'] in selected:child=r['target_id']
            if child and child not in selected:selected.add(child);changed=True
    return selected

def graph_view(data,target_id=None):
    selected={e['id'] for e in data['entities']} if target_id is None else scope_entities(data,target_id)
    # Context nodes are explicitly presentation context, not neural retrieval output.
    included=set(selected)
    if target_id is not None:
        for r in data['relations']:
            if r['source_id'] in selected and r['relation'] in ('USES_ENERGY','IMPORTS_FROM','BELONGS_TO'):included.add(r['target_id'])
    return dict(dataset_id=data['dataset_id'],dataset_version=data['version'],sha256=digest(data),source_type='simulation',boundary_id=data['boundary_id'],
        nodes=[e for e in data['entities'] if e['id'] in included],
        relations=[r for r in data['relations'] if r['source_id'] in included and r['target_id'] in included],
        scope_entity_ids=sorted(selected),context_entity_ids=sorted(included-selected),view_only=True,
        selection_method='topology_inspection_not_model_retrieval',model_trained=False)
