"""Two-layer R-GCN and shared-context attention for table-supported document relations."""

from functools import lru_cache

import numpy as np

from .kg_joint_schema import EDGE_TYPES, LABELS, MAX_CANDIDATES, NODE_TYPES


VERSION = 'document-rgcn-v2'
FEATURES = 8
EMBEDDING_SIZE = 32
HIDDEN = 24
MAX_NODES = 120


def _batch(graphs, embeddings):
    """Pack and normalize incoming messages separately for each relation type."""
    count = len(graphs)
    width = max(len(graph['nodes']) for graph in graphs)
    representation = np.zeros((count, width, len(NODE_TYPES) + EMBEDDING_SIZE), dtype=np.float32)
    adjacency = np.zeros((count, len(EDGE_TYPES), width, width), dtype=np.float32)
    context = np.zeros((count, width), dtype=np.float32)
    entity_pairs = np.empty((count, 2), dtype=np.int64)
    features = np.zeros((count, FEATURES + len(LABELS) - 1), dtype=np.float32)
    for index, graph in enumerate(graphs):
        size = len(graph['nodes'])
        for node, (kind, text) in enumerate(graph['nodes']):
            representation[index, node, NODE_TYPES.index(kind)] = 1
            representation[index, node, len(NODE_TYPES):] = .2 * embeddings[text]
        for kind, first, second in graph['edges']:
            if not (0 <= first < size and 0 <= second < size):
                raise ValueError('edge outside document graph')
            relation = EDGE_TYPES.index(kind)
            adjacency[index, relation, first, second] = 1
            adjacency[index, relation, second, first] = 1
        ids = graph['context']
        head, tail = graph['head'], graph['tail']
        if not ids or not all(0 <= node < size for node in (*ids, head, tail)) or len(graph['features']) != FEATURES:
            raise ValueError('invalid relation context')
        context[index, ids] = 1
        entity_pairs[index] = head, tail
        features[index, :FEATURES] = np.asarray(graph['features']) * 2
        features[index, FEATURES + LABELS[1:].index(graph['cue'])] = .25
    adjacency /= np.maximum(adjacency.sum(axis=-1, keepdims=True), 1)
    return representation, adjacency, context, entity_pairs, features


def _embeddings(graphs, encode, projection=None):
    texts = list(dict.fromkeys(text for graph in graphs for _, text in graph['nodes']))
    base = encode(texts)
    if projection is None:
        rng = np.random.default_rng(75)
        projection = rng.normal(0, 1 / np.sqrt(EMBEDDING_SIZE), (base.shape[1], EMBEDDING_SIZE)).astype(np.float32)
    vectors = base @ projection
    vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-8)
    return dict(zip(texts, vectors)), projection


def _logits(batch, params, xp):
    nodes, adjacency, context, pairs, features = batch

    def convolution(value, layer):
        neighbors = xp.einsum('brij,bjd->brid', adjacency, value)
        messages = xp.einsum('brid,rdh->bih', neighbors, params[f'relations_{layer}'])
        return xp.tanh(value @ params[f'self_{layer}'] + messages + params[f'bias_{layer}'])

    local = convolution(nodes, 1)
    global_nodes = .5 * (local + convolution(local, 2))
    index = xp.arange(nodes.shape[0])
    heads, tails = global_nodes[index, pairs[:, 0]], global_nodes[index, pairs[:, 1]]
    # The normalized product of two dot-product attention distributions is a softmax of their summed logits.
    affinity = xp.einsum('bnd,bd->bn', global_nodes, heads + tails) / np.sqrt(HIDDEN)
    affinity = affinity - 1e4 * (1 - context)
    attention = xp.exp(affinity - xp.amax(affinity, 1)[:, None]) * context
    attention = attention / xp.sum(attention, 1)[:, None]
    shared = xp.einsum('bn,bnd->bd', attention, global_nodes)
    paired = xp.concatenate((xp.tanh(heads + shared), xp.tanh(tails + shared), features), 1)
    hidden = xp.tanh(paired @ params['pair_head'] + params['pair_bias'])
    return hidden @ params['labels_head'] + params['labels_bias']


SHAPES = {
    'relations_1': (len(EDGE_TYPES), len(NODE_TYPES) + EMBEDDING_SIZE, HIDDEN),
    'relations_2': (len(EDGE_TYPES), HIDDEN, HIDDEN),
    'self_1': (len(NODE_TYPES) + EMBEDDING_SIZE, HIDDEN), 'self_2': (HIDDEN, HIDDEN),
    'bias_1': (HIDDEN,), 'bias_2': (HIDDEN,),
    'pair_head': (2 * HIDDEN + FEATURES + len(LABELS) - 1, HIDDEN), 'pair_bias': (HIDDEN,),
    'labels_head': (HIDDEN, 1), 'labels_bias': (1,),
}


def train(graphs, labels, encode):
    import torch

    if set(labels) != set(LABELS):
        raise ValueError('joint training requires positive and negative labels for all supported relations')
    torch.manual_seed(1203)
    torch.set_num_threads(2)
    embeddings, projection = _embeddings(graphs, encode)
    batch = tuple(torch.from_numpy(item) for item in _batch(graphs, embeddings))
    params = torch.nn.ParameterDict({name: torch.nn.Parameter(torch.zeros(shape) if len(shape) == 1
                                     else torch.randn(shape) * .07) for name, shape in SHAPES.items()})
    targets = torch.tensor([label != '无关系' for label in labels], dtype=torch.float32)
    scale = (1 - targets).sum() / targets.sum()
    first, *remaining = batch
    optimizer = torch.optim.AdamW(params.parameters(), lr=.012, weight_decay=.07)
    for _ in range(160):
        optimizer.zero_grad()
        augmented = first.clone()
        augmented[:, :, len(NODE_TYPES):] = torch.nn.functional.dropout(augmented[:, :, len(NODE_TYPES):], p=.4)
        logits = _logits((augmented, *remaining), params, torch)[:, 0]
        loss = torch.nn.functional.binary_cross_entropy_with_logits(logits, targets, pos_weight=scale)
        loss.backward()
        optimizer.step()
    return {'version': VERSION, 'labels': np.asarray(LABELS), 'projection': projection,
            **{name: value.detach().numpy() for name, value in params.items()}}


@lru_cache(maxsize=2)
def load(path, encoder):
    with np.load(path, allow_pickle=False) as artifact:
        if (str(artifact['version']) != VERSION or str(artifact['encoder']) != encoder
                or tuple(artifact['labels']) != LABELS or any(artifact[key].shape != shape for key, shape in SHAPES.items())):
            raise ValueError('graph model artifact is incompatible')
        return dict(artifact)


def predict(graphs, params, encode):
    if not 1 <= len(graphs) <= MAX_CANDIDATES or any(not 2 <= len(graph['nodes']) <= MAX_NODES for graph in graphs):
        raise ValueError('unsupported graph batch size')
    embeddings, _ = _embeddings(graphs, encode, params['projection'])
    results = []
    for offset in range(0, len(graphs), 24):
        batch = graphs[offset:offset + 24]
        logits = _logits(_batch(batch, embeddings), params, np)[:, 0]
        probabilities = 1 / (1 + np.exp(-np.clip(logits, -40, 40)))
        for graph, probability in zip(batch, probabilities):
            results.append({'label': graph['cue'] if probability >= .5 else '无关系',
                            'score': round(float(probability), 4)})
    return results
