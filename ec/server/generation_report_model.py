"""Temporal report extraction with a frozen Chinese BERT, BiLSTM–CRF and typed entity pairs."""

import argparse
from datetime import datetime, timedelta
from functools import lru_cache
import json
import os
from pathlib import Path
import random
import re
import sys

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer
import torch
from torch import nn
from torch.nn.utils.rnn import pack_padded_sequence, pad_packed_sequence, pad_sequence


TYPES = ('发电设施', '输电单位', '用电单位', '自然条件', '运行指标', '时间')
LABELS = ('O', *(f'{prefix}-{kind}' for kind in TYPES for prefix in ('B', 'I')))
RELATIONS = ('无关系', '属性', '连接', '影响', '供应')
THRESHOLD = .70
DATE = re.compile(r'(?P<year>20\d{2})\s*[-/年]\s*(?P<month>\d{1,2})\s*[-/月]\s*(?P<day>\d{1,2})日?'
                  r'(?:[ T]+(?P<hour>\d{1,2})[:：](?P<minute>\d{2})(?:[:：](?P<second>\d{2}))?)?')


def time_scope(match):
    """A reported date opens the relation from that moment and marks when it became known."""
    values = {key: int(value or 0) for key, value in match.groupdict().items()}
    try:
        date = datetime(**values)
    except ValueError:
        return {}
    stamp = date.isoformat()
    return {'valid_from': stamp, 'known_at': stamp}


def split_report(pages):
    for page, text in pages:
        current = {}
        for line in text.splitlines():
            dates = list(DATE.finditer(line))
            if re.match(r'^\s*(?:(?:日期|时间|运行日期)[：:]\s*)?20\d{2}[/年-]', line) and dates:
                rest = line[dates[0].end():].strip(' ：:—-')
                if rest in ('', '运行记录', '运行报告'):
                    current = time_scope(dates[0])
            for sentence in re.split(r'[。；！？;]+', line):
                sentence = sentence.strip()
                if not 5 <= len(sentence) <= 220:
                    continue
                found = list(DATE.finditer(sentence))
                if len(found) == 1:
                    current = time_scope(found[0])
                    scope = current
                elif found:
                    scope = {}
                else:
                    scope = current
                yield page, sentence, scope


class Encoder:
    def __init__(self, directory):
        self.tokenizer = Tokenizer.from_file(str(directory / 'tokenizer.json'))
        self.tokenizer.enable_truncation(max_length=256)
        self.tokenizer.enable_padding()
        settings = ort.SessionOptions()
        settings.intra_op_num_threads = 2
        settings.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(directory / 'model.onnx'), settings, providers=['CPUExecutionProvider'])
        self.width = self.session.get_outputs()[0].shape[-1]

    def encode(self, texts):
        for start in range(0, len(texts), 16):
            items = self.tokenizer.encode_batch(texts[start:start + 16])
            fields = {'input_ids': 'ids', 'attention_mask': 'attention_mask', 'token_type_ids': 'type_ids'}
            feed = {item.name: np.asarray([getattr(row, fields[item.name]) for row in items], dtype=np.int64)
                    for item in self.session.get_inputs()}
            vectors = self.session.run(None, feed)[0]
            for row, features in zip(items, vectors):
                indices = [i for i, (a, b) in enumerate(row.offsets) if b > a]
                yield torch.from_numpy(features[indices]), [row.offsets[i] for i in indices]


class EntityCRF(nn.Module):
    def __init__(self, width):
        super().__init__()
        self.project = nn.Linear(width, 80)
        self.lstm = nn.LSTM(80, 48, batch_first=True, bidirectional=True)
        self.head = nn.Linear(96, len(LABELS))
        self.transition = nn.Parameter(torch.zeros(len(LABELS), len(LABELS)))
        self.start = nn.Parameter(torch.zeros(len(LABELS)))
        self.end = nn.Parameter(torch.zeros(len(LABELS)))
        legal = torch.ones(len(LABELS), len(LABELS), dtype=torch.bool)
        for index, tag in enumerate(LABELS):
            if tag.startswith('I-'):
                legal[:, index] = torch.tensor([prev[2:] == tag[2:] for prev in LABELS])
        self.register_buffer('legal', legal)
        self.register_buffer('can_start', torch.tensor([not tag.startswith('I-') for tag in LABELS]))

    def emissions(self, features, lengths):
        packed = pack_padded_sequence(self.project(features), lengths, batch_first=True, enforce_sorted=False)
        output, _ = self.lstm(packed)
        return self.head(pad_packed_sequence(output, batch_first=True)[0])

    def loss(self, features, lengths, targets):
        emissions = self.emissions(features, lengths)
        transition = self.transition.masked_fill(~self.legal, -1e4)
        start = self.start.masked_fill(~self.can_start, -1e4)
        total = start + emissions[:, 0]
        batch = torch.arange(len(lengths))
        score = start[targets[:, 0]] + emissions[batch, 0, targets[:, 0]]
        for index in range(1, emissions.shape[1]):
            active = lengths > index
            next_tag = targets[:, index]
            extra = transition[targets[:, index - 1], next_tag] + emissions[batch, index, next_tag]
            score += extra * active
            proposed = (total[:, :, None] + transition).logsumexp(dim=1) + emissions[:, index]
            total = torch.where(active[:, None], proposed, total)
        score += self.end[targets[batch, lengths - 1]]
        return ((total + self.end).logsumexp(dim=-1) - score).mean()

    def predict(self, features, lengths):
        emissions = self.emissions(features, lengths)
        transition = self.transition.masked_fill(~self.legal, -1e4)
        decoded = []
        for row, length in zip(emissions, lengths):
            score = self.start.masked_fill(~self.can_start, -1e4) + row[0]
            history = []
            for step in row[1:length]:
                score, previous = (score[:, None] + transition).max(dim=0)
                history.append(previous)
                score = score + step
            path = [(score + self.end).argmax().item()]
            for previous in reversed(history):
                path.append(previous[path[-1]].item())
            decoded.append(path[::-1])
        return decoded


def tagged_sentence(sentence, first, second):
    roles = sorted(((first, 0), (second, 1)))
    chunks, positions, last = [], [0, 0], 0
    offset = 0
    # Patent formula (5): <S:type>head</S:type> and <O:type>tail</O:type> give n + 4 tokens.
    for (begin, end, kind), role in roles:
        tag = 'SO'[role]
        opening = sentence[last:begin] + f'<{tag}:{kind}>'
        chunks.append(opening)
        offset += len(opening)
        positions[role] = offset
        marked = sentence[begin:end] + f'</{tag}:{kind}>'
        chunks.append(marked)
        offset += len(marked)
        last = end
    return ''.join(chunks) + sentence[last:], positions


def pair_vectors(encoder, candidates):
    marked = [tagged_sentence(sentence, left, right) for sentence, left, right in candidates]
    for (features, offsets), (_, positions) in zip(encoder.encode([text for text, _ in marked]), marked):
        indices = [next((i for i, (start, end) in enumerate(offsets) if start <= index < end), None)
                   for index in positions]
        yield torch.cat([features[i] for i in indices]) if None not in indices else None


def relation_head(width):
    return nn.Sequential(nn.Linear(2 * width, 96), nn.GELU(), nn.Dropout(.12), nn.Linear(96, len(RELATIONS)))


def spans_from_labels(offsets, path):
    spans = []
    for (start, end), tag in zip(offsets, (LABELS[index] for index in path)):
        if tag.startswith('B-'):
            spans.append((start, end, tag[2:]))
        elif tag.startswith('I-') and spans and spans[-1][2] == tag[2:]:
            spans[-1] = (spans[-1][0], end, tag[2:])
    return [span for span in spans if span[1] - span[0] >= 2]


def make_batch(rows):
    return pad_sequence(rows, batch_first=True), torch.tensor([len(row) for row in rows])


@torch.inference_mode()
def extract(encoder, named_entities, classifier, pages, *, include_mentions=False):
    sentences = list(split_report(pages))[:320]
    pairs, evidence = [], []
    count = 0
    mentions = []
    for start in range(0, len(sentences), 16):
        chunk = sentences[start:start + 16]
        encoded = list(encoder.encode([sentence for _, sentence, _ in chunk]))
        rows, offsets = zip(*encoded)
        labels = named_entities.predict(*make_batch(rows))
        for (page, sentence, scope), token_offsets, path in zip(chunk, offsets, labels):
            spans = [span for span in spans_from_labels(token_offsets, path) if span[2] != '时间'][:6]
            count += len(spans)
            if include_mentions:
                mentions.extend({'page': page, 'text': sentence[start:end], 'type': kind} for start, end, kind in spans)
            for left in spans:
                for right in spans:
                    if left == right or sentence[left[0]:left[1]] == sentence[right[0]:right[1]]:
                        continue
                    pairs.append((sentence, left, right))
                    evidence.append((page, scope))
    edges = {}
    for start in range(0, min(len(pairs), 1200), 32):
        batch = pairs[start:start + 32]
        vectors = list(pair_vectors(encoder, batch))
        for index, features in enumerate(vectors):
            if features is None:
                continue
            confidence, label = classifier(features).softmax(dim=-1).max(dim=-1)
            if label == 0 or confidence < THRESHOLD:
                continue
            page, scope = evidence[start + index]
            sentence, (a, b, head_type), (c, d, tail_type) = batch[index]
            head, tail = sentence[a:b], sentence[c:d]
            if any(character in head + tail for character in '【】：《》、，。'):
                continue
            predicate = RELATIONS[label]
            key = (head, predicate, tail, tuple(scope.items()))
            edge = edges.setdefault(key, {'subject': head, 'predicate': predicate, 'object': tail,
                                          'subject_type': head_type, 'object_type': tail_type,
                                          **scope, 'evidence': []})
            edge['evidence'].append({'page': page, 'text': sentence, 'score': round(confidence.item(), 4)})
    nodes = {edge[role]: edge[role + '_type'] for edge in edges.values() for role in ('subject', 'object')}
    return {'edges': list(edges.values()), 'nodes': [{'label': label, 'type': kind} for label, kind in nodes.items()],
            'report_entities': count, 'report_sentences': len(sentences),
            'graph_extractor': 'BERT-BiLSTM-CRF + BERT 实体类型标记',
            **({'entity_mentions': mentions} if include_mentions else {})}


def train(encoder, named_entities, classifier, samples):
    examples = []
    pairs, relation_labels = [], []
    for sample, (vector, offsets) in zip(samples, encoder.encode([item['text'] for item in samples])):
        tags = []
        spans = [tuple(span) for span in sample['entities']]
        for start, end in offsets:
            span = next((item for item in spans if start < item[1] and end > item[0]), None)
            tags.append(LABELS.index(f"{'B' if start <= span[0] else 'I'}-{span[2]}") if span else 0)
        examples.append((vector, torch.tensor(tags)))
        for i, first in enumerate(spans):
            for j, second in enumerate(spans):
                if i == j or '时间' in (first[2], second[2]):
                    continue
                relation = next((kind for head, kind, tail in sample['relations'] if (head, tail) == (i, j)), RELATIONS[0])
                pairs.append((sample['text'], first, second))
                relation_labels.append(RELATIONS.index(relation))
    optimizer = torch.optim.AdamW(named_entities.parameters(), lr=.003)
    rng = random.Random(91)
    for _ in range(24):
        rng.shuffle(examples)
        for start in range(0, len(examples), 16):
            features, targets = zip(*examples[start:start + 16])
            loss = named_entities.loss(*make_batch(features), pad_sequence(targets, batch_first=True))
            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(named_entities.parameters(), 5)
            optimizer.step()
    rows = [(features, label) for features, label in zip(pair_vectors(encoder, pairs), relation_labels)
            if features is not None]
    features = torch.stack([item[0] for item in rows])
    targets = torch.tensor([item[1] for item in rows])
    optimizer = torch.optim.AdamW(classifier.parameters(), lr=.003)
    for _ in range(45):
        for batch in torch.randperm(len(rows)).split(32):
            loss = nn.functional.cross_entropy(classifier(features[batch]), targets[batch])
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument('--encoder', type=Path, required=True)
    cli.add_argument('--model', type=Path, required=True)
    cli.add_argument('--train', type=Path)
    args = cli.parse_args()
    torch.set_num_threads(2)
    torch.manual_seed(91)
    encoder = Encoder(args.encoder)
    entities, relations = EntityCRF(encoder.width), relation_head(encoder.width)
    if args.train:
        samples = json.loads(args.train.read_text(encoding='utf-8'))
        train(encoder, entities, relations, samples)
        torch.save({'entities': entities.state_dict(), 'relations': relations.state_dict()}, args.model)
    else:
        checkpoint = torch.load(args.model, map_location='cpu', weights_only=True)
        entities.load_state_dict(checkpoint['entities'])
        relations.load_state_dict(checkpoint['relations'])
        payload = json.load(sys.stdin)
        print(json.dumps(extract(encoder, entities.eval(), relations.eval(), payload['pages'],
                                 include_mentions=payload.get('include_mentions', False)), ensure_ascii=True))


if __name__ == '__main__':
    main()
