"""Fetch only official BERT files, pin revision and verify upstream SHA-256/size."""
import hashlib
import json
from pathlib import Path
import requests
from factor.config import ROOT

REPO='google-bert/bert-base-chinese'
FILES=('config.json','vocab.txt','tokenizer.json','tokenizer_config.json','model.safetensors','README.md')

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):h.update(block)
    return h.hexdigest()

def main():
    root=ROOT/'data/models';root.mkdir(parents=True,exist_ok=True)
    record=root/'bert-source.json'
    if record.exists():revision=json.loads(record.read_text(encoding='utf-8'))['revision']
    else:
        r=requests.get(f'https://huggingface.co/api/models/{REPO}',timeout=40);r.raise_for_status();revision=r.json()['sha']
    response=requests.get(f'https://huggingface.co/api/models/{REPO}/revision/{revision}?blobs=true',timeout=40)
    response.raise_for_status();metadata=response.json();entries={f['rfilename']:f for f in metadata['siblings']}
    target=root/'bert-base-chinese';target.mkdir(exist_ok=True);results={}
    print('Official repository:',REPO,'revision:',revision,flush=True)
    for name in FILES:
        entry=entries[name];expected=entry.get('lfs',{}).get('sha256');path=target/name
        if not(path.exists() and path.stat().st_size==entry['size'] and (expected is None or sha(path)==expected)):
            part=target/(name+'.part');download=requests.get(f'https://huggingface.co/{REPO}/resolve/{revision}/{name}',stream=True,timeout=(40,90))
            download.raise_for_status();size=0;next_progress=32*1024*1024
            with part.open('wb') as output:
                for block in download.iter_content(1024*1024):
                    output.write(block);size+=len(block)
                    if size>=next_progress:print(name,size,'/',entry['size'],flush=True);next_progress+=32*1024*1024
            if size!=entry['size'] or expected and sha(part)!=expected:raise ValueError('上游文件大小或SHA-256不一致: '+name)
            part.replace(path)
        results[name]=dict(size=path.stat().st_size,sha256=sha(path),upstream_lfs_sha256=expected)
        print('Verified',name,results[name]['size'],flush=True)
    source=dict(repository=REPO,url=f'https://huggingface.co/{REPO}',revision=revision,license='Apache-2.0',files=results,
        pretrained=True,random_initialization=False,format='upstream safetensors, not pickle',local_directory='data/models/bert-base-chinese')
    record.write_text(json.dumps(source,ensure_ascii=False,indent=2),encoding='utf-8')
    print('BERT_ASSETS_READY',flush=True)

if __name__=='__main__':main()
