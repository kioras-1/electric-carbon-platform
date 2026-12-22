"""A shared sparse document R-GCN and character-aligned joint attention."""

from functools import lru_cache

import numpy as np

from .kg_joint_schema import EDGE_TYPES, LABELS, NODE_TYPES


VERSION = 'document-rgcn-char-v1'
WIDTH = 24
SHAPES = {'relation1': (len(EDGE_TYPES), WIDTH + len(NODE_TYPES), WIDTH),
          'relation2': (len(EDGE_TYPES), WIDTH, WIDTH),
          'self1': (WIDTH + len(NODE_TYPES), WIDTH), 'self2': (WIDTH, WIDTH),
          'pair': (WIDTH * 2 + 8 + len(LABELS) - 1, WIDTH),
          'output': (WIDTH, len(LABELS)), 'bias': (len(LABELS),)}


def inputs(document, pairs, encode, characters, projection):
    texts = [text for _, text in document['nodes']]
    unique = list(dict.fromkeys(texts))
    vectors = dict(zip(unique, encode(unique) @ projection))
    values = np.zeros((len(texts), len(NODE_TYPES) + WIDTH), dtype=np.float32)
    for i, (kind, text) in enumerate(document['nodes']):
        values[i, NODE_TYPES.index(kind)] = 1
        values[i, len(NODE_TYPES):] = vectors[text]
    indices = []
    for kind in EDGE_TYPES:
        links = [(i, j) for label, i, j in document['edges'] if label == kind]
        if links:
            left, right = np.asarray(links).T
            indices.append((np.concatenate((left, right)), np.concatenate((right, left))))
        else:
            indices.append((np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)))
    # Preserve document order and include every sentence mentioning either entity.
    contexts = []
    for pair in pairs:
        joined = '。'.join(texts[index] for index in pair['context'])
        contexts.append(joined if len(joined) <= 4096 else joined[:2048] + '。' + joined[-2048:])
    aligned = dict(zip(dict.fromkeys(contexts), characters(list(dict.fromkeys(contexts)), projection)))
    width = max(len(value) for value in aligned.values())
    tokens = np.zeros((len(pairs), width, WIDTH), dtype=np.float32)
    mask = np.zeros((len(pairs), width), dtype=bool)
    features = np.zeros((len(pairs), 8 + len(LABELS) - 1), dtype=np.float32)
    for i, (pair, context) in enumerate(zip(pairs, contexts)):
        vector = aligned[context]
        tokens[i, :len(vector)] = vector
        mask[i, :len(vector)] = True
        features[i, :8] = pair['features']
        if pair.get('cue') in LABELS[1:]:
            features[i, 8 + LABELS[1:].index(pair['cue'])] = 1
        elif 'context_features' in pair:
            features[i, 8:] = np.asarray(pair['context_features'])
    pair_ids = np.array([(pair['head'], pair['tail']) for pair in pairs])
    return values, indices, tokens, mask, features, pair_ids


def logits(batch, weights, torch=None, *, augment=False):
    values, edges, tokens, mask, features, pairs = batch
    lib = torch or np
    if torch:
        values, tokens, mask, features, pairs = map(torch.from_numpy, (values, tokens, mask, features, pairs))
        if augment:
            token_keep = (torch.rand((len(pairs), 1, 1)) >= .35).float()
            tokens = tokens * token_keep
            values = torch.cat((values[:, :len(NODE_TYPES)],
                                torch.nn.functional.dropout(values[:, len(NODE_TYPES):], p=.35)), 1)

    def convolution(data, number):
        total = data @ weights[f'self{number}']
        for rel, (destination, source) in enumerate(edges):
            if not len(destination):
                continue
            counts = np.maximum(np.bincount(destination, minlength=len(data)), 1)[destination]
            messages = (data[source] @ weights[f'relation{number}'][rel])
            if torch:
                total = total.index_add(0, torch.from_numpy(destination),
                                        messages / torch.from_numpy(counts.astype(np.float32))[:, None])
            else:
                np.add.at(total, destination, messages / counts[:, None])
        return lib.tanh(total)

    local = convolution(values, 1)
    state = .5 * (local + convolution(local, 2))
    heads, tails = state[pairs[:, 0]], state[pairs[:, 1]]
    scores = (tokens * (heads + tails)[:, None]).sum(-1) / np.sqrt(WIDTH)
    if torch:
        attention = scores.masked_fill(~mask, -1e4).softmax(1)
        concat = torch.cat
    else:
        scores = np.where(mask, scores, -1e4)
        attention = np.exp(scores - scores.max(axis=1, keepdims=True)) * mask
        attention /= attention.sum(axis=1, keepdims=True).clip(min=1e-8)
        concat = np.concatenate
    pooled = (attention[..., None] * tokens).sum(1)
    mixed = concat((lib.tanh(heads + pooled), lib.tanh(tails + pooled), features * 2), 1)
    result = lib.tanh(mixed @ weights['pair']) @ weights['output'] + weights['bias']
    if 'context_readout' in weights:
        result = result + (features * 2) @ weights['context_readout']
    return result


def train(documents, encode, characters):
    import torch

    torch.set_num_threads(2)
    torch.manual_seed(145)
    size = encode(['电碳'])[0].shape[-1]
    projection = np.random.default_rng(145).normal(0, 1 / np.sqrt(WIDTH), (size, WIDTH)).astype(np.float32)
    projection *= 3
    batches = [(inputs(row['document'], row['pairs'], encode, characters, projection),
                torch.tensor([LABELS.index(label) for label in row['labels']])) for row in documents]
    open_pairs = any('context_features' in pair for row in documents for pair in row['pairs'])
    shapes = {**SHAPES, **({'context_readout': (8 + len(LABELS) - 1, len(LABELS))} if open_pairs else {})}
    weights = torch.nn.ParameterDict({name: torch.nn.Parameter(torch.zeros(shape) if name in ('bias', 'context_readout')
                                     else torch.randn(shape) * .13) for name, shape in shapes.items()})
    optimizer = torch.optim.AdamW(weights.parameters(), lr=.015, weight_decay=.03)
    for _ in range(60):
        for index in torch.randperm(len(batches)):
            batch, targets = batches[index]
            optimizer.zero_grad()
            loss = torch.nn.functional.cross_entropy(logits(batch, weights, torch, augment=open_pairs), targets)
            if open_pairs:
                plain = torch.from_numpy(batch[4]) * 2 @ weights['context_readout'] + weights['bias']
                loss = loss + .6 * torch.nn.functional.cross_entropy(plain, targets)
            loss.backward()
            optimizer.step()
    return {'version': VERSION, 'projection': projection,
            **{name: value.detach().numpy() for name, value in weights.items()}}


@lru_cache(maxsize=2)
def load(path, encoder):
    with np.load(path, allow_pickle=False) as model:
        if str(model['version']) != VERSION or str(model['encoder']) != encoder:
            raise ValueError('Incompatible document graph model')
        return dict(model)


def predict(document, pairs, weights, encode, characters):
    if not 1 <= len(pairs) <= 300 or not 2 <= len(document['nodes']) <= 20000:
        raise ValueError('Unsupported document graph size')
    matrix = logits(inputs(document, pairs, encode, characters, weights['projection']), weights)
    probs = np.exp(matrix - matrix.max(axis=1, keepdims=True))
    probs /= probs.sum(axis=1, keepdims=True)
    return [{'label': LABELS[row.argmax()], 'score': float(row.max())} for row in probs]
