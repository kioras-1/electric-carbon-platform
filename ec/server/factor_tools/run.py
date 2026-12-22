"""Offline A2-owned maintenance tools; never invoked by the web service."""
import argparse
import json
from pathlib import Path
import shutil
import sys

SERVER=Path(__file__).resolve().parents[1]
RESOURCES=SERVER/'factor_resources'
sys.path.insert(0,str(SERVER))

def main():
    parser=argparse.ArgumentParser(description='A2 patent-2 offline checks and isolated workspace export')
    parser.add_argument('action',choices=['check-model','check-samples','prepare-workspace'])
    parser.add_argument('--destination',type=Path)
    args=parser.parse_args()
    if args.action=='check-model':
        from factor.model_status import model_status
        status=model_status(RESOURCES/'data');print(json.dumps(status,ensure_ascii=False,indent=2));return 0 if status['model_trained'] else 1
    if args.action=='check-samples':
        from factor.knowledge.store import Store
        from factor.retrieval.samples import build_bundle,SampleRepository
        from factor.retrieval.validation import validate_bundle
        from factor.knowledge.generator import digest
        data=Store(RESOURCES/'data/knowledge.sqlite3',RESOURCES/'contracts').get('factor-demo-v1',1)
        frozen=SampleRepository(RESOURCES/'data/training/query-samples-v1').manifest()
        assert frozen['dataset_sha256']==digest(data)
        report=validate_bundle(data,build_bundle(data,RESOURCES/'contracts'));print(json.dumps(report,ensure_ascii=False,indent=2));return 0
    if args.destination is None:parser.error('prepare-workspace requires --destination')
    target=args.destination.resolve()
    if target.is_relative_to(SERVER.resolve()) or target.exists() and any(target.iterdir()):
        parser.error('destination must be a new/empty folder outside ec/server; active resources are never overwritten')
    target.mkdir(parents=True,exist_ok=True)
    shutil.copytree(SERVER/'factor',target/'factor',ignore=shutil.ignore_patterns('__pycache__'))
    for name in ('data','contracts','resources'):shutil.copytree(RESOURCES/name,target/name)
    (target/'config').mkdir();shutil.copyfile(Path(__file__).with_name('default-config.json'),target/'config/default.json')
    for script in Path(__file__).with_name('source').glob('*.py'):shutil.copyfile(script,target/script.name)
    shutil.copytree(SERVER.parents[1]/'docs/factor-migration/implementation',target/'docs')
    print('Prepared isolated offline workspace: '+str(target));print('Existing frozen versions remain protected. Establish a new version before changing training/data.');return 0

if __name__=='__main__':sys.exit(main())
