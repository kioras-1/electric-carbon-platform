"""Annotated sentence patterns to bootstrap the local operating-report extractor."""

from datetime import date, timedelta
import json
import random
import sys


SAMPLES = {
    '发电设施': '甲水力发电站 乙水电站 丙光伏电站 丁风电场 龙潭水电站 南湾发电厂 东河机组 清水河水电站',
    '输电单位': '云南电网 供电公司 区域电网 华南电网 东区变电站 北部调度中心 县级供电局',
    '用电单位': '矿业公司 居民小区 化工厂 城区用户 钢铁厂 工业园区 制造企业',
    '自然条件': '径流量 降水量 入库流量 日照时长 平均风速 水头高度 水库水位 空气湿度 环境温度 流速',
    '运行指标': '发电量 上网电量 可用机组 出力 电机转速 负荷 用电量 装机容量',
}
# A linked pair is first in semantic order, including patterns with reverse textual order.
PATTERNS = {
    '影响': (
        '{a}影响{b}', '{a}变化会影响{b}', '{b}受{a}影响', '{b}随{a}变化而变化',
        '{a}偏低，导致{b}下降', '{a}是影响{b}的主要因素', '监测显示，{a}增加会提高{b}',
        '{a}对{b}有直接影响', '{a}变化对{b}产生影响',
    ),
    '属性': ('{a}的{b}为52.6', '{a}记录的{b}为36.1', '{a}的主要运行指标包括{b}', '统计{a}的{b}'),
    '连接': ('{a}连接{b}', '{a}与{b}并网连接', '{a}经专线接入{b}', '运行记录：{a}接入{b}'),
    '供应': ('{a}为{b}供电', '{a}向{b}供应电力', '{a}的电力供给{b}', '{b}所需电力由{a}供应'),
    '无关系': ('同时记录{a}与{b}', '本次只核对{a}，并另行记录{b}', '对照{a}及{b}的台账',
             '{a}和{b}没有关联', '本项提及{a}及{b}'),
}


def annotated():
    rng = random.Random(6604)
    items = []
    for relation, patterns in PATTERNS.items():
        for pattern in patterns:
            for index in range(11):
                roles = {
                    '影响': ('自然条件' if index % 3 else '运行指标', '运行指标'),
                    '属性': ('发电设施', '运行指标' if index % 2 else '自然条件'),
                    '连接': ('发电设施', '输电单位'),
                    '供应': ('输电单位' if index % 2 else '发电设施', '用电单位'),
                    '无关系': tuple(rng.sample(list(SAMPLES), 2)),
                }[relation]
                first, second = [rng.choice(SAMPLES[role].split()) for role in roles]
                if first == second:
                    continue
                stamp = date(2025, 10, 1) + timedelta(days=rng.randrange(65))
                prefix = rng.choice(('', '调度记录显示，', f'{stamp.isoformat()} 08:00，',
                                     f'{stamp.year}年{stamp.month}月{stamp.day}日运行记录：'))
                text = prefix + pattern.format(a=first, b=second)
                a, b = text.index(first), text.index(second)
                spans = [[a, a + len(first), roles[0]], [b, b + len(second), roles[1]]]
                if prefix.startswith(str(stamp.year)):
                    stop = prefix.index('，') if '，' in prefix else prefix.index('运行')
                    spans.append([0, stop, '时间'])
                items.append({'text': text, 'entities': spans,
                              'relations': [[0, relation, 1]] if relation != '无关系' else []})
    items.extend({'text': sentence, 'entities': [], 'relations': []} for sentence in (
        '本期记录已复核', '下期另行报告', '累计完成计划的百分之七十', '本表自发布之日起实施',
        '报告审核完毕', '现场未发现异常', '数据整理阶段结束', '附件另附台账'))
    return items


if __name__ == '__main__':
    with open(sys.argv[1], 'w', encoding='utf-8') as target:
        json.dump(annotated(), target, ensure_ascii=False)
