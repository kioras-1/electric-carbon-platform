"""Offline, explicit preparation from bundled KG snapshot; no UI generation API."""
import argparse
import json
from pathlib import Path
from factor.config import ROOT,load_settings
from factor.knowledge.generator import generate,canonical,digest
from factor.knowledge.store import Store

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--version',type=int,default=1);parser.add_argument('--dataset-id',default='factor-demo-v1');args=parser.parse_args()
    settings=load_settings();data=generate(ROOT/'resources',args.dataset_id,args.version)
    output=settings.data_dir/'datasets'/f"{args.dataset_id}-v{args.version}.json"
    from factor.knowledge.validation import validate_dataset
    validate_dataset(data,settings.resource_dir)
    if output.exists():
        old=json.loads(output.read_text(encoding='utf-8'))
        if digest(old)!=digest(data):raise ValueError('冻结文件内容冲突，不覆盖')
    result=Store(settings.data_dir/'knowledge.sqlite3',settings.resource_dir).put(data)
    output.parent.mkdir(parents=True,exist_ok=True)
    if not output.exists():
        temporary=output.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');temporary.replace(output)
    result['normalized_counts']=Store(settings.data_dir/'knowledge.sqlite3').audit_normalized(args.dataset_id,args.version)
    (ROOT/'docs/stage-2-data-summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=True,indent=2))

if __name__=='__main__':main()
