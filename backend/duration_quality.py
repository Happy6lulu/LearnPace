"""Conservative, auditable history quality policy; never deletes source records."""
import math
import re
from statistics import median

POLICY_VERSION = 'duration-quality-v1'
MIN_PEERS = 5
DAY_MS = 86400000


def comparable(task, spec):
    """Unknown metadata is not evidence of a match or a conflict."""
    if spec.get('assisted') or spec.get('scopeChanged'):
        return False
    if task.kind == 'arithmetic':
        match = re.fullmatch(r'arithmetic-v[12]:([^:]+):(\d+):(\d+):complete-and-correct', spec.get('signature', ''))
        if not match:
            return False
        operations, maximum, count = match.groups()
        return (operations == task.operations and int(maximum) == task.maxNumber
                and 0.5 <= int(count) / task.totalUnits <= 2)
    for field in ('difficulty', 'foundation'):
        current, previous = getattr(task, field), spec.get(field, 'unknown')
        if current != 'unknown' and previous != 'unknown' and current != previous:
            return False
    return True


def select_history(hits, task, before, limit=5):
    """Mark extremes only inside the same known peer group; favor recent evidence.

    Five *other* peers are required. MAD needs a factor-of-three guard as tiny
    timing differences should not make realistic variation an outlier.
    RRF scores remain untouched; selectionScore records this separate policy.
    """
    def group(item):
        spec = item.get('taskMetadata') or {}
        if task.kind == 'arithmetic':
            return (task.operations, task.maxNumber)
        fields = tuple(spec.get(k, 'unknown') for k in ('domain', 'topic', 'difficulty', 'foundation'))
        return fields if all(v and v != 'unknown' for v in fields) else None

    def seconds(item):
        value = item['actualSeconds']
        if task.kind == 'arithmetic':
            count = int(item['taskSpec'].split(':')[3])
            value /= count
        return value

    result = []
    for item, fusion in hits:
        item = dict(item)
        peer_group = group(item)
        peers = [seconds(other) for other, _ in hits
                 if other['id'] != item['id'] and peer_group is not None and group(other) == peer_group]
        unusual = False
        if len(peers) >= MIN_PEERS:
            center = median(peers)
            mad = median(abs(value - center) for value in peers)
            value = seconds(item)
            unusual = ((value > center * 3 or value < center / 3)
                       and abs(value - center) > 3.5 * 1.4826 * mad)
        age_days = max(0, before - item['recordedAt']) / DAY_MS
        recency = max(0.1, math.exp2(-age_days / 90))
        quality_weight = 0.25 if unusual else 1.0
        item['quality'] = {'policyVersion': POLICY_VERSION, 'unusual': unusual,
                           'peerCount': len(peers), 'outlierWeight': quality_weight,
                           'recencyWeight': recency, 'selectionScore': fusion * recency * quality_weight}
        result.append(item)
    return sorted(result, key=lambda item: (-item['quality']['selectionScore'], item['id']))[:limit]
