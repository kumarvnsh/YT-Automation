"""Serialize evidence whole; sample values structurally for small local contexts."""
from __future__ import annotations

import json


def snapshot_json(evidence, limit=None):
    """Never cut serialized JSON. Full-size engines receive every source value.

    Local models get complete records sampled across each large list, including
    both ends of its history. Every section and scalar metric remains present.
    An explicit coverage note prevents treating omitted rows as a source fault.
    """
    def encode(value):
        return json.dumps(value, default=str, ensure_ascii=False, separators=(',', ':'))

    full = encode(evidence)
    if limit is None or len(full) <= limit:
        return full
    data = json.loads(full)  # detach: sampling must not mutate the saved evidence
    coverage = {}

    def candidates(value, path=()):
        if isinstance(value, dict):
            for key, child in value.items():
                yield from candidates(child, (*path, key))
        elif isinstance(value, list):
            if len(value) > 1:
                yield len(encode(value)), path, value
            for index, child in enumerate(value):
                yield from candidates(child, (*path, index))
        elif isinstance(value, str) and len(value) > 256:
            yield len(encode(value)), path, value

    while True:
        result = encode({'_snapshot_coverage': {
            'mode': 'sampled_for_local_context',
            'note': 'Evidence abbreviated for memory limits. Lists are sampled in original order, '
                    'including both ends. Omitted rows/text are unavailable in this local sample; '
                    'this is not source JSON truncation or evidence of a pipeline fault. '
                    'Do not calculate whole-channel totals or medians from sampled rows.',
            'reductions': coverage}, 'data': data})
        if len(result) <= limit:
            return result
        largest = max(candidates(data), key=lambda item: item[0], default=None)
        if largest is None:
            # Fail the local engine rather than silently lose entire sections.
            raise ValueError('Evidence sections cannot fit the local context budget')
        _, path, value = largest
        if isinstance(value, list):
            count = max(1, len(value) // 2)
            # A singleton keeps the newest end; otherwise retain both endpoints.
            indices = [len(value) - 1] if count == 1 else [i * (len(value) - 1) // (count - 1) for i in range(count)]
            reduced = [value[i] for i in indices]
        else:
            reduced = value[:max(128, len(value) // 2 - 32)] + ' [text abbreviated]'
        label = '.'.join(map(str, path))
        coverage[label] = {'original': coverage.get(label, {}).get('original', len(value)), 'included': len(reduced)}
        if not path:
            data = reduced
        else:
            parent = data
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = reduced
