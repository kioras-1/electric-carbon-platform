"""Shared schema for table-supported document graphs."""

LABELS = ('无关系', '使用', '消耗', '产生', '供给', '采用')
NODE_TYPES = ('实体', '提及', '句子', '表格三元组')
EDGE_TYPES = ('实体-提及', '提及-提及', '句子-实体', '句子-句子', '实体-表格三元组', '相邻句')
MODEL_NAME = '表文联合抽取（R-GCN）'
MAX_CANDIDATES = 300
