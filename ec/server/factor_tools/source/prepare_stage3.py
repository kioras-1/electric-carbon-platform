"""Prepare graph-grounded query samples offline; never trains or downloads models."""
import argparse
import json
from factor.config import ROOT,load_settings
from factor.knowledge.store import Store
from factor.retrieval.samples import build_bundle,write_bundle,BUNDLE_ID
from factor.retrieval.validation import validate_bundle

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--check-only',action='store_true');args=parser.parse_args()
    settings=load_settings();data=Store(settings.data_dir/'knowledge.sqlite3',settings.resource_dir).get('factor-demo-v1',1)
    bundle=build_bundle(data,settings.resource_dir);report=validate_bundle(data,bundle)
    if not args.check_only:
        report['created']=write_bundle(settings.data_dir/'training'/BUNDLE_ID,bundle)
        (ROOT/'docs/stage-3-data-summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))

if __name__=='__main__':main()
