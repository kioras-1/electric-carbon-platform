"""Read SQLite KG snapshot and audit normalized temporal tables; no writes or data generation."""
import json
from factor.knowledge.validation import DataValidationError
from factor.knowledge.store import TABLES

def read_snapshot(store,dataset_id,version):
    data=store.get(dataset_id,version)
    store.audit_normalized(dataset_id,version)
    with store.connect() as db:
        for table in TABLES:
            rows=db.execute(f'SELECT * FROM {table} WHERE dataset_id=? AND version=?',(dataset_id,version)).fetchall()
            for row in rows:
                payload=json.loads(row['payload'])
                for key in row.keys():
                    if key not in ('dataset_id','version','payload') and row[key]!=payload.get(key):
                        raise DataValidationError(table+' 规范化索引/数值列与冻结记录不一致: '+key)
    return data
