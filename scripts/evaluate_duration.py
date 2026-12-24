"""Read-only, paired evaluation of saved forecasts against user completion clocks.

No new model calls, fabricated timings, database writes, or test database data.
Private snapshots stay under ignored data/test-runs; reports use anonymous aliases.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import mean, median

from backend.duration_contracts import TIMING_BASIS

ALGORITHM = 'llm-hybrid-quality-v3'


def finite_positive(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def metrics(rows, field):
    if not rows:
        return {'n': 0, 'mae_minutes': None, 'median_absolute_error_minutes': None,
                'coverage': None, 'mean_interval_width_minutes': None, 'mean_signed_error_minutes': None}
    errors = [(row[field][0] + row[field][1]) / 2 - row['actual_minutes'] for row in rows]
    return {'n': len(rows), 'mae_minutes': mean(abs(error) for error in errors),
            'median_absolute_error_minutes': median(abs(error) for error in errors),
            'coverage': mean(low <= row['actual_minutes'] <= high for row in rows for low, high in [row[field]]),
            'mean_interval_width_minutes': mean(high - low for low, high in (row[field] for row in rows)),
            'mean_signed_error_minutes': mean(errors)}


def signature(task):
    if task.get('kind') != 'arithmetic':
        return None
    operation = task.get('operations')
    version = 'v1' if operation == 'add-subtract' else 'v2'
    return f"arithmetic-{version}:{operation}:{task.get('maxNumber')}:{task.get('totalUnits')}:complete-and-correct"


def eligible(record):
    return (record['timing_basis'] == TIMING_BASIS and record['calibration_eligible']
            and record['passed'] and record['time_valid'] and not record['disputed']
            and finite_positive(record['seconds']))


def compatible_signatures(current, previous):
    pattern = r'(arithmetic-v[12]):([^:]+):(\d+):(\d+):complete-and-correct'
    current, previous = re.fullmatch(pattern, current or ''), re.fullmatch(pattern, previous or '')
    if not current or not previous:
        return False
    version, operation, maximum, count = current.groups()
    old_version, old_operation, old_maximum, old_count = previous.groups()
    return (int(count) > 0 and version == old_version and operation == old_operation
            and maximum == old_maximum and .5 <= int(old_count) / int(count) <= 2)


def compare(rows):
    baseline, personal = metrics(rows, 'initial'), metrics(rows, 'forecast')
    reduction = (1 - personal['mae_minutes'] / baseline['mae_minutes']) if rows and baseline['mae_minutes'] else None
    return {'initial': baseline, 'personal': personal, 'mae_reduction_fraction': reduction,
            'improved_tasks': sum(abs(mean(row['forecast']) - row['actual_minutes']) <
                                  abs(mean(row['initial']) - row['actual_minutes']) for row in rows)}


def evaluate(snapshot):
    records = snapshot['completions']
    by_local_id = {row['local_id']: row for row in records}
    conversations = {row['id']: row for row in snapshot['conversations']}
    excluded = Counter()
    paired = []
    selected_by_session = set()
    for record in sorted(records, key=lambda row: (row['at_ms'], row['id'])):
        if not eligible(record):
            excluded['old_basis_or_ineligible_completion'] += 1
            continue
        sid = record['original_session_id']
        if sid in selected_by_session:
            excluded['duplicate_completed_session'] += 1
            continue
        conversation = conversations.get(sid)
        if not conversation or conversation['is_sample']:
            excluded['missing_or_demo_session'] += 1
            continue
        clock = conversation.get('study') or {}
        effective = clock.get('effectiveSeconds')
        parts = [clock.get(k) for k in ('effectiveSeconds', 'hiddenSeconds', 'unclassifiedSeconds')]
        if (clock.get('basis') != TIMING_BASIS or clock.get('uncertain') or clock.get('unclassifiedSeconds') != 0
                or not finite_positive(effective) or abs(effective - record['seconds']) > .01
                or any(not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 for value in parts)
                or abs(sum(parts) - conversation['seconds']) > 1
                or not 0 <= clock.get('waitingSeconds', -1) <= effective):
            excluded['clock_inconsistent'] += 1
            continue
        displayed = conversation['displayed_interval']
        # Use the forecast actually installed as the task's initial interval,
        # before its first issued question. Never pick by error after completion.
        candidates = [row for row in snapshot['forecasts'] if row['conversation_id'] == sid
                      and row['created_ms'] < record['at_ms']
                      and row['created_ms'] <= conversation['first_question_ms']
                      and row['result'].get('algorithmVersion') == ALGORITHM
                      and [row['result'].get('low'), row['result'].get('high')] == displayed
                      and signature(row['result'].get('task') or {}) == record['signature']]
        if not candidates:
            excluded['no_matching_prepractice_displayed_forecast'] += 1
            continue
        chosen = min(candidates, key=lambda row: (row['created_ms'], row['id']))
        forecast = chosen['result']
        task = forecast['task']
        initial = [task.get('initialLow'), task.get('initialHigh')]
        if not all(finite_positive(value) for value in initial + displayed) or initial[0] > initial[1] or displayed[0] > displayed[1]:
            excluded['invalid_interval'] += 1
            continue
        references = forecast.get('sampleIds') or []
        if forecast.get('basis') == 'personal-history':
            if (forecast.get('timingBasis') != TIMING_BASIS or not references
                    or len(set(references)) != len(references) or forecast.get('sampleCount') != len(references)):
                excluded['invalid_personal_history_metadata'] += 1
                continue
            if any(ref not in by_local_id or not eligible(by_local_id[ref])
                   or by_local_id[ref]['original_session_id'] == sid
                   or by_local_id[ref]['at_ms'] >= chosen['created_ms']
                   or not compatible_signatures(record['signature'], by_local_id[ref]['signature']) for ref in references):
                excluded['invalid_or_future_history'] += 1
                continue
        elif forecast.get('basis') != 'model-initial' or references or forecast.get('sampleCount') != 0:
            excluded['invalid_cold_start_metadata'] += 1
            continue
        selected_by_session.add(sid)
        extra = record.get('extra') or {}
        zero_timed = extra.get('timedAttempts', 0) < extra.get('totalAttempts', 0)
        reference_zero_timed = any((by_local_id[ref].get('extra') or {}).get('timedAttempts', 0) <
                                  (by_local_id[ref].get('extra') or {}).get('totalAttempts', 0) for ref in references)
        paired.append({'alias': f'task-{len(paired) + 1:02}', 'completed_ms': record['at_ms'],
                       'signature': record['signature'], 'basis': forecast['basis'],
                       'actual_minutes': record['seconds'] / 60, 'initial': initial, 'forecast': displayed,
                       'history_samples': len(references), 'has_zero_timed_attempts': zero_timed,
                       'references_have_zero_timed_attempts': reference_zero_timed,
                       'same_session_forecasts': sum(row['conversation_id'] == sid for row in snapshot['forecasts'])})
    personal = [row for row in paired if row['basis'] == 'personal-history']
    clean = [row for row in personal if not row['has_zero_timed_attempts']]
    clean_history = [row for row in clean if not row['references_have_zero_timed_attempts']]
    return {'scope': 'Single learner, user-declared real arithmetic practice; persisted development data only',
            'timing_basis': TIMING_BASIS, 'algorithm': ALGORITHM,
            'method': 'Same-task paired comparison of saved pre-retrieval initial interval and displayed personal interval; midpoint MAE',
            'counts': {'completion_records': len(records), 'forecast_records': len(snapshot['forecasts']),
                       'eligible_current_basis': sum(eligible(row) for row in records),
                       'paired_completed_tasks': len(paired), 'personal_tasks': len(personal),
                       'extra_forecasts_in_paired_sessions': sum(row['same_session_forecasts'] - 1 for row in paired),
                       'cold_start_tasks': len(paired) - len(personal), 'excluded': dict(excluded)},
            'paired_personal_comparison': compare(personal),
            'all_displayed_forecasts': metrics(paired, 'forecast'),
            'cold_start_displayed': metrics([row for row in paired if row['basis'] == 'model-initial'], 'forecast'),
            'sensitivity_excluding_zero_timed_tasks': compare(clean),
            'sensitivity_also_excluding_their_history_references': compare(clean_history),
            'tasks': paired,
            'limitations': ['One learner and small sample; not a multi-user or general-course result.',
                           'Forecasts share saved algorithm/timing labels; per-request Git revisions were not persisted.',
                           'Initial proposal is before explicit history retrieval but may see profile/context; not a blinded no-history ablation.',
                           'User declared real usage; database cannot independently establish attention or outside assistance.',
                           'Zero-time answer groups are disclosed with sensitivity analyses, not silently removed.',
                           'No new model requests, replayed predictions, synthetic durations or test database samples.']}


def read_snapshot(learner):
    import sqlalchemy as sa
    from backend.db import database_url, make_engine, schema as t
    engine = make_engine(database_url())
    try:
        with engine.connect() as db:
            db.exec_driver_sql('SET TRANSACTION READ ONLY')
            records = [dict(row) for row in db.execute(sa.select(t.completions).where(t.completions.c.learner_id == learner)).mappings()]
            forecasts = [dict(row) for row in db.execute(sa.select(t.duration_forecasts).where(t.duration_forecasts.c.learner_id == learner)).mappings()]
            conversations = []
            for record in {row['original_session_id'] for row in records}:
                row = db.execute(sa.select(t.conversations).where(t.conversations.c.learner_id == learner,
                    t.conversations.c.id == record)).mappings().first()
                task = db.execute(sa.select(t.tasks).where(t.tasks.c.learner_id == learner, t.tasks.c.id == record)).mappings().first()
                if not row or not task:
                    continue
                issued = [message['at_ms'] for message in db.execute(sa.select(t.messages.c.at_ms, t.messages.c.text).where(
                    t.messages.c.conversation_id == record, t.messages.c.role == 'assistant')).mappings()
                    if re.search(r'^开始这一组，计入本次总题数', message['text'])]
                conversations.append({'id': record, 'is_sample': row['is_sample'], 'seconds': row['seconds'],
                    'study': (row['extra'] or {}).get('studyTiming'),
                    'displayed_interval': [task['personal_low'], task['personal_high']],
                    'first_question_ms': min(issued) if issued else -1})
            return {'captured_utc': datetime.now(timezone.utc).isoformat(), 'completions': records,
                    'forecasts': forecasts, 'conversations': conversations}
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--learner', default='development-default')
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--private-snapshot', type=Path, default=Path('data/test-runs/duration-real-20261117/private-snapshot.json'))
    args = parser.parse_args()
    snapshot = json.loads(args.snapshot.read_text(encoding='utf-8')) if args.snapshot else read_snapshot(args.learner)
    if not args.snapshot:
        private_path = args.private_snapshot.resolve()
        private_root = (Path(__file__).resolve().parents[1] / 'data/test-runs').resolve()
        if not private_path.is_relative_to(private_root):
            raise ValueError('Private snapshots must stay under ignored data/test-runs')
        private_path.parent.mkdir(parents=True, exist_ok=True)
        private_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding='utf-8')
    result = evaluate(snapshot)
    result['captured_utc'] = snapshot['captured_utc']
    result['snapshot_sha256'] = hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items() if key not in ('tasks', 'limitations')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
