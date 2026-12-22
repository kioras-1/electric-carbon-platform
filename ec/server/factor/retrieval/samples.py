"""Build separate model features and offline supervision; freeze split before training."""
from collections import Counter
from datetime import datetime,timedelta
import hashlib
import json
from pathlib import Path
from factor.config import ROOT
from factor.knowledge.generator import canonical,digest
from factor.knowledge.validation import validate_dataset
from .queries import query_specs,render_query,semantic_group_id,SPLITS,TEMPLATES
from .candidates import build_candidates,candidate_set_id
from .annotation import annotate

BUNDLE_ID='query-samples-v1'
FILE_KEYS={'samples':'queries.jsonl','candidate_sets':'candidates.jsonl','labels':'labels.jsonl','split':'split-manifest.json'}

def sha_bytes(value):return hashlib.sha256(value).hexdigest()

def build_bundle(data,contract_dir=None):
    validate_dataset(data,contract_dir)
    data_sha=digest(data);samples=[];labels=[];candidate_sets={};assignments={name:[] for name in SPLITS}
    for split,templates,query in query_specs(data):
        gid=semantic_group_id(data,query,data_sha);cid=candidate_set_id(data,query,data_sha)
        if cid not in candidate_sets:candidate_sets[cid]=build_candidates(data,query,data_sha)
        label=annotate(data,query,candidate_sets[cid],data_sha);label['split']=split;labels.append(label)
        assignments[split].append(gid)
        for template in templates:
            rendered=render_query(data,query,template)
            sid='s-'+digest(dict(group_id=gid,template_id=template,query_text=rendered['query_text']))[:24]
            samples.append(dict(sample_id=sid,query_group_id=gid,split=split,template_id=template,query=query,
                                query_text=rendered['query_text'],candidate_set_id=cid))
    samples.sort(key=lambda s:s['sample_id']);labels.sort(key=lambda s:s['query_group_id'])
    candidates=sorted(candidate_sets.values(),key=lambda s:s['candidate_set_id'])
    label_index={label['query_group_id']:label for label in labels};candidate_index=candidate_sets
    stats={}
    for split in SPLITS:
        selected=[s for s in samples if s['split']==split]
        pairs=sum(len(candidate_index[s['candidate_set_id']]['candidates']) for s in selected)
        positives=sum(len(label_index[s['query_group_id']]['positive_entity_ids']) for s in selected)
        stats[split]=dict(samples=len(selected),query_groups=len(set(s['query_group_id'] for s in selected)),
                          candidate_sets=len(set(s['candidate_set_id'] for s in selected)),candidate_pairs=pairs,positive_pairs=positives,negative_pairs=pairs-positives)
    split=dict(version='query-split-v1',strategy='disjoint_days_and_disjoint_template_families_with_grouped_paraphrases',seed=20261210,
               partitions={name:dict(query_group_ids=sorted(ids),sample_ids=[s['sample_id'] for s in samples if s['split']==name],
                                    day_indices=SPLITS[name]['day_indices'],template_ids=SPLITS[name]['templates']) for name,ids in assignments.items()},
               shared_graph=True,shared_entity_vocabulary=True,unseen_entity_benchmark=False,
               policy='同义表达不跨集、查询时间不重叠、模板族不交叠；实体及正确实体集合可以复用，不声称跨图泛化')
    source_hashes={name:sha_bytes(Path(__file__).with_name(name).read_bytes()) for name in ('queries.py','candidates.py','annotation.py','samples.py')}
    contract_file=Path(contract_dir or ROOT/'contracts')/'training-v1.json'
    manifest=dict(bundle_id=BUNDLE_ID,bundle_version=1,contract_version='1.0',training_contract_sha256=sha_bytes(contract_file.read_bytes()),dataset_id=data['dataset_id'],dataset_version=data['version'],dataset_sha256=data_sha,
                  source_code_sha256=source_hashes,template_ids=list(TEMPLATES),templates=TEMPLATES,
                  sample_count=len(samples),query_group_count=len(labels),candidate_set_count=len(candidates),
                  candidate_pairs=sum(x['candidate_pairs'] for x in stats.values()),split_counts=stats,
                  model_ready=False,model_trained=False,tokenized=False,bert_assets_loaded=False,
                  supervision_source='offline KG/record annotation, not a model prediction',
                  model_input_whitelist=['query_text','candidate.features.path_text','candidate.features.context_texts','candidate.features.candidate_kind','candidate.features.path_hops'],
                  forbidden_model_inputs=['labels','target_distribution','positive_entity_ids','negative_entity_ids','evidence','split','sample_id','query_group_id','template_id','candidate_set_id','candidate.provenance','candidate.entity_id','candidate.entity_name'],
                  target_semantics='读取因子计算属性所需的原子机组或外部直接因子拥有者；地域、电厂、能源保留为候选上下文，避免重复求和',
                  files={})
    return dict(samples=samples,labels=labels,candidate_sets=candidates,split=split,manifest=manifest)

def serialized_files(bundle):
    files={}
    for key,name in FILE_KEYS.items():
        if key=='split':text=json.dumps(bundle[key],ensure_ascii=False,sort_keys=True,indent=2)+'\n'
        else:text='\n'.join(canonical(row) for row in bundle[key])+'\n'
        files[name]=text.encode('utf-8')
    manifest=dict(bundle['manifest']);manifest['files']={name:sha_bytes(content) for name,content in files.items()};manifest['frozen']=True
    files['manifest.json']=(json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode('utf-8')
    return files

def write_bundle(directory,bundle):
    import os
    import shutil
    import tempfile
    directory=Path(directory);files=serialized_files(bundle)
    if directory.exists():
        if set(p.name for p in directory.iterdir())!=set(files) or any(not (directory/name).is_file() or (directory/name).read_bytes()!=content for name,content in files.items()):
            raise ValueError('冻结样本版本已存在且内容不同；不覆盖，请建立新的样本版本')
        return False
    directory.parent.mkdir(parents=True,exist_ok=True)
    temporary=Path(tempfile.mkdtemp(prefix='sample-preparation-',dir=directory.parent))
    try:
        for name,content in files.items():(temporary/name).write_bytes(content)
        # Single directory rename publishes the complete bundle, never partial files.
        os.rename(temporary,directory)
    finally:
        if temporary.exists():
            resolved=temporary.resolve();assert resolved.parent==directory.parent.resolve() and resolved.name.startswith('sample-preparation-')
            shutil.rmtree(resolved)
    return True

class SampleRepository:
    def __init__(self,directory):self.directory=Path(directory)
    def manifest(self):
        if not self.directory.exists():raise KeyError('第三阶段样本尚未准备')
        manifest=json.loads((self.directory/'manifest.json').read_text(encoding='utf-8'))
        if manifest.get('frozen') is not True or set(manifest.get('files',{}))!=set(FILE_KEYS.values()):raise ValueError('样本版本清单不完整')
        for name,expected in manifest['files'].items():
            path=self.directory/name
            if not path.is_file() or sha_bytes(path.read_bytes())!=expected:raise ValueError('冻结样本文件摘要不一致：'+name)
        return manifest
    def load(self):
        manifest=self.manifest();bundle={'manifest':manifest}
        for key,name in FILE_KEYS.items():
            text=(self.directory/name).read_text(encoding='utf-8')
            bundle[key]=json.loads(text) if key=='split' else [json.loads(line) for line in text.splitlines() if line]
        return bundle
    def page(self,split='train',limit=5,offset=0):
        if split not in SPLITS:raise ValueError('split 必须为 train/validation/test')
        if type(limit) is not int or not 1<=limit<=20 or type(offset) is not int or offset<0:raise ValueError('limit 为 1..20，offset 为非负整数')
        self.manifest()
        rows=[json.loads(line) for line in (self.directory/'queries.jsonl').read_text(encoding='utf-8').splitlines() if line]
        rows=[row for row in rows if row['split']==split]
        return dict(split=split,total=len(rows),limit=limit,offset=offset,samples=rows[offset:offset+limit],model_trained=False)
    def detail(self,sample_id):
        bundle=self.load();sample=next((s for s in bundle['samples'] if s['sample_id']==sample_id),None)
        if sample is None:raise KeyError('样本不存在')
        label=next(s for s in bundle['labels'] if s['query_group_id']==sample['query_group_id'])
        candidates=next(s for s in bundle['candidate_sets'] if s['candidate_set_id']==sample['candidate_set_id'])
        return dict(sample=sample,candidate_set=candidates,annotation=label,model_trained=False,
                    notice='annotation 是离线训练标签，不是模型预测；模型输入仅使用契约白名单字段')
