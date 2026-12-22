"""Audit training artifacts, graph evidence and held-out partitions before training."""
from collections import Counter,defaultdict
from datetime import datetime,timedelta
import json
import math
from factor.knowledge.generator import digest,canonical
from .queries import normalize_query,render_query,semantic_group_id,SPLITS
from .candidates import candidate_set_id,FEATURE_KEYS,temporal_relations
from .annotation import annotate

class SampleValidationError(ValueError):pass

def validate_bundle(data,bundle):
    def require(condition,text):
        if not condition:raise SampleValidationError(text)
    try:canonical(bundle)
    except (ValueError,TypeError) as error:raise SampleValidationError('样本必须是有限值 JSON') from error
    sha=digest(data);manifest=bundle['manifest'];samples=bundle['samples'];labels=bundle['labels'];sets=bundle['candidate_sets'];split=bundle['split']
    require(manifest['dataset_sha256']==sha,'样本来源图谱摘要不符')
    require((len(samples),len(labels),len(sets))==(1710,630,294),'首版样本、查询组或候选集数量不符')
    require((manifest['sample_count'],manifest['query_group_count'],manifest['candidate_set_count'])==(len(samples),len(labels),len(sets)),'清单总数与实际文件不符')
    entity_ids={e['id'] for e in data['entities']};entities={e['id']:e for e in data['entities']};relations={r['id']:r for r in data['relations']}
    records={r['record_id']:r for key in ('generation_records','fuel_records','capacity_records','transfer_records','external_factor_records') for r in data[key]}
    transfers={r['record_id']:r for r in data['transfer_records']}
    candidates={c['candidate_set_id']:c for c in sets};truth={label['query_group_id']:label for label in labels}
    require(len(candidates)==len(sets) and len(truth)==len(labels),'候选集或标注 ID 重复')
    pair_count=0;hard_negative_groups=0;split_groups=defaultdict(set);split_samples=defaultdict(set);split_records=defaultdict(set);texts=set();sample_ids=set()
    checked_sets=set();checked_groups=set();start=datetime.fromisoformat(data['period_start'])
    for sample in samples:
        require(set(sample)=={'sample_id','query_group_id','split','template_id','query','query_text','candidate_set_id'},'样本字段中混入未约定内容')
        query=normalize_query(data,sample['query']);part=sample['split']
        require(part in SPLITS and sample['template_id'] in SPLITS[part]['templates'],'模板族进入错误分区')
        a=datetime.fromisoformat(query['time_start']);b=datetime.fromisoformat(query['time_end'])
        day=(a-start).days;last_day=(b-timedelta(microseconds=1)-start).days
        require(day==last_day and day in SPLITS[part]['day_indices'],'查询时间跨越分区或分配错误')
        require(sample['query_text']==render_query(data,query,sample['template_id'])['query_text'],'查询文本与实际条件不一致')
        require(sample['query_text'] not in texts and sample['sample_id'] not in sample_ids,'重复表达或样本 ID')
        texts.add(sample['query_text']);sample_ids.add(sample['sample_id'])
        gid=semantic_group_id(data,query,sha);cid=candidate_set_id(data,query,sha)
        require(sample['query_group_id']==gid and sample['candidate_set_id']==cid,'查询组/候选引用不一致')
        require(cid in candidates and gid in truth,'缺少候选或标注')
        group=truth[gid];candidate=candidates[cid]
        require(group['split']==part and group['query']==query,'同义表达组跨集或标注查询不一致')
        split_groups[part].add(gid);split_samples[part].add(sample['sample_id']);pair_count+=len(candidate['candidates'])
        if cid not in checked_sets:
            require(candidate['dataset_sha256']==sha and candidate['contains_supervision'] is False and candidate['model_trained'] is False,'候选来源或状态不符')
            ids=[c['entity_id'] for c in candidate['candidates']]
            require(len(ids)==len(set(ids))==23 and set(ids)==entity_ids-{query['target_id']},'候选不完整、重复或提前按答案过滤')
            require(ids==sorted(ids,key=lambda i:digest([cid,i])),'候选排序不符，不能按正负标签排序')
            temporal=temporal_relations(data,query)
            require(candidate['query_graph_context']==[dict(relation_id=rid,**value) for rid,value in sorted(temporal.items())],'时段图谱事实与候选输入不一致')
            for c in candidate['candidates']:
                features=c['features'];require(set(features)==FEATURE_KEYS,'模型特征混入标签或未知字段')
                require(features['candidate_kind']==entities[c['entity_id']]['kind'],'候选类型错误')
                require(isinstance(features['path_text'],str) and features['path_text'].endswith('[候选实体]'),'候选终点未屏蔽或路径文本为空')
                require(isinstance(features['context_texts'],list) and all(isinstance(x,str) for x in features['context_texts']),'上下文文本结构错误')
                require(not any(token in canonical(features) for token in ('positive_entity_ids','negative_entity_ids','target_distribution','正确答案','正样本','负样本')),'模型输入中泄漏监督标签')
                current=query['target_id'];path_ids=[]
                for step in c['provenance']['path']:
                    require(step['direction'] in ('forward','reverse'),'未知路径方向')
                    require(step['relation_id'] in relations and step['from_id']==current,'路径不能追溯到图谱')
                    r=relations[step['relation_id']]
                    require(step['relation']==r['relation'],'路径关系类型与图谱不一致')
                    actual=(r['source_id'],r['target_id']) if step['direction']=='forward' else (r['target_id'],r['source_id'])
                    require((step['from_id'],step['to_id'])==actual,'关系方向不一致')
                    current=step['to_id'];path_ids.append(r['id'])
                require(current==c['entity_id'] and features['path_hops']==len(path_ids),'路径终点或跳数错误')
                expected={r['id'] for r in data['relations'] if c['entity_id'] in (r['source_id'],r['target_id'])}-set(path_ids)
                require(set(c['provenance']['context_relation_ids'])==expected,'上下文未排除路径边或遗漏邻接关系')
                require(len(features['context_texts'])==len(expected),'上下文特征数量不符')
                relevant={rid for key in set(path_ids)|expected for rid in temporal.get(key,{}).get('record_ids',[])}
                require(set(c['provenance']['temporal_record_ids'])==relevant,'路径时间事实无对应记录')
            checked_sets.add(cid)
        positive=set(group['positive_entity_ids']);negative=set(group['negative_entity_ids']);ids=set(c['entity_id'] for c in candidate['candidates'])
        require(positive and negative and not positive&negative and positive|negative==ids,'正负标签不完整或无有效负样本')
        distribution=group['target_distribution']
        require(set(distribution)==ids and math.isclose(sum(distribution.values()),1.,abs_tol=1e-12),'KL 标签分布不归一化')
        require(all(math.isclose(distribution[i],1/len(positive) if i in positive else 0.,abs_tol=1e-12) for i in ids),'标签概率与正样本集合不一致')
        if gid not in checked_groups:
            expected=annotate(data,query,candidate,sha);expected['split']=part
            require(group==expected,'标注或证据与图谱/记录不一致')
            ids_used=set(group['exchange_record_ids'])|set(group['excluded_internal_flow_record_ids'])
            for evidence in group['evidence'].values():ids_used.update(evidence['record_ids'])
            for rid in ids_used:
                require(rid in records and query['time_start']<=records[rid]['time_start']<query['time_end'],'标签证据不在查询时段')
            split_records[part].update(ids_used)
            if any(entities[e]['kind']=='unit' for e in negative):hard_negative_groups+=1
            checked_groups.add(gid)
    require(set(checked_sets)==set(candidates) and set(checked_groups)==set(truth),'存在未被样本引用的候选或标签')
    for part in SPLITS:
        p=split['partitions'][part]
        require(set(p['sample_ids'])==split_samples[part] and set(p['query_group_ids'])==split_groups[part],'冻结划分与样本不符')
        require(p['day_indices']==SPLITS[part]['day_indices'] and p['template_ids']==SPLITS[part]['templates'],'时间或模板划分发生变化')
    for a,b in [('train','validation'),('train','test'),('validation','test')]:
        require(not split_groups[a]&split_groups[b],'语义改写组跨集泄漏')
        require(not split_samples[a]&split_samples[b],'样本跨集重复')
        require(not split_records[a]&split_records[b],'监督使用的时序记录跨集重叠')
        require(not set(SPLITS[a]['templates'])&set(SPLITS[b]['templates']),'模板族跨集泄漏')
    actual=Counter(s['split'] for s in samples)
    require(actual=={'train':1440,'validation':180,'test':90},'分区样本数量不符')
    require(pair_count==manifest['candidate_pairs']==39330,'查询候选对数量不一致')
    for part in SPLITS:
        rows=[s for s in samples if s['split']==part]
        positives=sum(len(truth[s['query_group_id']]['positive_entity_ids']) for s in rows)
        pairs=sum(len(candidates[s['candidate_set_id']]['candidates']) for s in rows)
        expected=dict(samples=len(rows),query_groups=len(split_groups[part]),candidate_sets=len({s['candidate_set_id'] for s in rows}),candidate_pairs=pairs,positive_pairs=positives,negative_pairs=pairs-positives)
        require(expected==manifest['split_counts'][part],'清单分区计数与实际不一致')
    return dict(valid=True,samples=len(samples),query_groups=len(labels),candidate_sets=len(sets),candidate_pairs=pair_count,
        split_counts=manifest['split_counts'],candidate_coverage=1.0,all_queries_have_positive_and_negative=True,
        groups_with_unit_hard_negatives=hard_negative_groups,duplicate_query_texts=0,group_overlap=0,temporal_evidence_overlap=0,template_family_overlap=0,
        label_fields_separated=True,shared_graph_and_entities=True,unseen_entity_generalization_claim=False,
        max_candidate_path_hops=max(c['features']['path_hops'] for row in sets for c in row['candidates']),model_trained=False)
