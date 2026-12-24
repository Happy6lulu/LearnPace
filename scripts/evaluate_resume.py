"""Reproducible local retrieval evaluation; never invent duration ground truth.

Run from repo root: python -m scripts.evaluate_resume --output evals/results/local.json
Private source snapshots are stored only under ignored data/test-runs/.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
import time
from types import SimpleNamespace
import uuid

import sqlalchemy as sa
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def ranking_metrics(retrieved, relevant, k=5):
    """Passage-level Recall/Hit/MRR at k. Duplicate results never inflate recall."""
    relevant = set(relevant)
    if not relevant:
        raise ValueError('A query requires at least one relevant passage')
    top = retrieved[:k]
    found = relevant & set(top)
    first = next((i for i, item in enumerate(top, 1) if item in relevant), None)
    return {'recall_at_5': len(found) / len(relevant), 'hit_at_5': float(bool(found)),
            'mrr_at_5': 1 / first if first else 0.0}


def percentile(values, proportion):
    if not values:
        raise ValueError('No observations')
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * proportion) - 1)]


def validate_labels(dataset, passages):
    available = {item['alias'] for item in passages}
    ids = [item['id'] for item in dataset['queries']]
    if len(ids) != len(set(ids)) or not ids:
        raise ValueError('Query IDs must be unique and nonempty')
    for item in dataset['queries']:
        if not item['query'].strip() or not item['relevant'] or not set(item['relevant']) <= available:
            raise ValueError('Invalid relevance labels: ' + item['id'])


def snapshot_material(learner):
    """Read-only export of exactly one owned material version; never dump credentials."""
    from backend.db import database_url, make_engine, schema as t
    engine = make_engine(database_url())
    try:
        with engine.connect() as db:
            versions = list(db.execute(sa.select(t.versions.c.id).where(t.versions.c.learner_id == learner)).scalars())
            if len(versions) != 1:
                raise ValueError('Expected exactly one owned material; provide an explicit existing snapshot otherwise')
            rows = [dict(row) for row in db.execute(sa.select(t.version_chunks.c.id,
                t.version_chunks.c.ordinal, t.version_chunks.c.content).where(
                t.version_chunks.c.version_id == versions[0]).order_by(t.version_chunks.c.ordinal)).mappings()]
        return {'source': 'read-only development MySQL material snapshot', 'chunks': rows}
    finally:
        engine.dispose()


def duration_availability():
    """Count evidence without exporting goals, answers, learner IDs or synthetic timings."""
    from backend.db import database_url, make_engine, schema as t
    output = {}
    for label, test in [('development', False), ('test', True)]:
        url = database_url(test)
        if not url:
            output[label] = {'configured': False}
            continue
        engine = make_engine(url)
        try:
            with engine.connect() as db:
                eligible = [t.learning_records.c.eligible == True, t.learning_records.c.completed == True,
                    t.learning_records.c.timing_valid == True, t.learning_records.c.disputed == False,
                    t.learning_records.c.effective_duration > 0]
                arithmetic_eligible = [t.completions.c.calibration_eligible == True,
                    t.completions.c.kind == 'arithmetic', t.completions.c.passed == True,
                    t.completions.c.time_valid == True, t.completions.c.disputed == False,
                    t.completions.c.seconds > 0]
                paired = list(db.execute(sa.select(t.duration_forecasts.c.result).join(t.completions,
                    sa.and_(t.completions.c.original_session_id == t.duration_forecasts.c.conversation_id,
                            t.completions.c.learner_id == t.duration_forecasts.c.learner_id)).where(
                    *arithmetic_eligible, t.duration_forecasts.c.created_ms < t.completions.c.at_ms)).scalars())
                algorithms = {}
                for forecast in paired:
                    name = forecast.get('algorithmVersion', 'unspecified')
                    algorithms[name] = algorithms.get(name, 0) + 1
                output[label] = {
                    'records': db.execute(sa.select(sa.func.count()).select_from(t.learning_records)).scalar_one(),
                    'eligible_records': db.execute(sa.select(sa.func.count()).select_from(t.learning_records).where(*eligible)).scalar_one(),
                    'forecast_records': db.execute(sa.select(sa.func.count()).select_from(t.duration_forecasts)).scalar_one(),
                    'eligible_arithmetic_records': db.execute(sa.select(sa.func.count()).select_from(t.completions).where(*arithmetic_eligible)).scalar_one(),
                    'paired_arithmetic_forecasts_by_algorithm': algorithms,
                }
        finally:
            engine.dispose()
    status = ('insufficient_real_longitudinal_data' if output.get('development', {}).get('eligible_records', 0) < 2
              else 'requires_independently_validated_paired_predictions')
    return {'status': status, 'mae_minutes': None,
            'reason': 'Current learning forecasts lack real longitudinal completion data; legacy arithmetic time-quality-v1 predictions and test/browser acceptance timings cannot validate current LLM personalization.',
            'counts': output}


def evaluate(snapshot, dataset, workdir, repeats):
    from backend import hybrid_retrieval as hybrid, semantic_vectors
    if fingerprint(snapshot) != dataset['corpus_sha256']:
        raise ValueError('Corpus differs from the one used for relevance annotation; relabel a new dataset version')
    passages = []
    size = dataset['passage_chars']
    for chunk in snapshot['chunks']:
        for offset in range(0, len(chunk['content']), size):
            text = chunk['content'][offset:offset + size]
            if text.strip():
                passages.append({'id': chunk['id'] + ':' + str(offset),
                    'alias': f"{chunk['ordinal']}:{offset}", 'text': text})
    validate_labels(dataset, passages)
    # Freeze all labels and sources before the first model/index call.
    manifest = {'dataset_sha256': fingerprint(dataset), 'corpus_sha256': fingerprint(snapshot),
                'queries': len(dataset['queries']), 'chunks': len(snapshot['chunks']), 'passages': len(passages)}
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    os.environ['CHROMA_PATH'] = str((workdir / 'chroma').resolve())
    engine = SimpleNamespace(url=make_url('mysql+pymysql://localhost/resume_evaluation'))
    items = [(p['id'], p['text'], {'alias': p['alias'], 'text': p['text'], '_hybridId': p['id']}) for p in passages]
    def batches():
        return [items[i:i + 128] for i in range(0, len(items), 128)]
    def retrieve(method, query):
        if method == 'bm25':
            index = hybrid.BM25(query)
            for identity, text, payload in items:
                index.add(identity, text, payload)
            return index.rank(5)
        if method == 'vector':
            return hybrid.chroma_index.search(engine, 'benchmark', 'material', batches(), query,
                                               limit=20, minimum=.55)[:5]
        return hybrid.search(engine, 'benchmark', 'material', batches(), query, limit=5, minimum=.55)
    started = time.perf_counter()
    retrieve('hybrid', dataset['queries'][0]['query'])
    build_ms = (time.perf_counter() - started) * 1000
    methods = ('bm25', 'vector', 'hybrid')
    rows = {method: [] for method in methods}
    times = {method: [] for method in methods}
    stable = {method: True for method in methods}
    first_rankings = {}
    rng = random.Random(20261116)
    for repeat in range(repeats):
        queries = list(dataset['queries'])
        rng.shuffle(queries)
        for query in queries:
            order = list(methods)
            rng.shuffle(order)
            for method in order:
                started = time.perf_counter()
                hits = retrieve(method, query['query'])
                elapsed = (time.perf_counter() - started) * 1000
                ranking = [item['alias'] for item, _ in hits]
                times[method].append(elapsed)
                identity = (method, query['id'])
                if identity in first_rankings:
                    stable[method] &= first_rankings[identity] == ranking
                else:
                    first_rankings[identity] = ranking
                    rows[method].append({'query_id': query['id'], 'ranking': ranking,
                        **ranking_metrics(ranking, query['relevant'])})
        print(f'Completed retrieval repeat {repeat + 1}/{repeats}', flush=True)
    metrics = {}
    for method in methods:
        metrics[method] = {name: sum(item[name] for item in rows[method]) / len(rows[method])
            for name in ('recall_at_5', 'hit_at_5', 'mrr_at_5')}
        metrics[method].update(warm_p50_ms=percentile(times[method], .5),
            warm_p95_ms=percentile(times[method], .95), measured_requests=len(times[method]),
            rankings_stable_across_repeats=stable[method])
    return {'manifest': manifest, 'model': semantic_vectors.MODEL_NAME,
        'parameters': {'rrf_bm25': .55, 'rrf_vector': .45, 'rrf_k': 60,
                       'candidates_per_route': 20, 'top_k': 5, 'minimum_vector_similarity': .55},
        'environment': {'python': platform.python_version(), 'platform': platform.platform(),
                        'processor': platform.processor()},
        'protocol': {'label_source': dataset['label_source'], 'repeats': repeats,
            'metrics_unit': '300-character passage; macro Recall@5, Hit@5 and MRR@5 over unique queries',
            'latency_scope': 'single-process retrieval core including cached-index synchronization and real query embedding; excludes SQL, HTTP and LLM; cold initialization excluded',
            'cold_model_index_first_query_ms': build_ms,
            'limitations': 'Single uploaded document; agent-authored non-independent labels; small exploratory set, not a held-out benchmark or human learning study; no tuning after seeing scores.'},
        'metrics': metrics, 'per_query': rows}


def evaluate_live_reader(snapshot, dataset, workdir, repeats, learner, expected):
    """Measure the real application reader, including SQL, with isolated derived indexes."""
    from backend.db import database_url, make_engine
    from backend.mcp_server import LearningReader
    if fingerprint(snapshot_material(learner)) != fingerprint(snapshot):
        raise ValueError('Live material changed since snapshot')
    os.environ['CHROMA_PATH'] = str((workdir / 'live-chroma').resolve())
    engine = make_engine(database_url())
    try:
        reader = LearningReader(engine, learner)
        reader.excerpts(query=dataset['queries'][0]['query'])  # Build outside warm timings.
        expected_rankings = {item['query_id']: item['ranking'] for item in expected}
        measurements = []
        matches = True
        rows = []
        for repeat in range(repeats):
            queries = list(dataset['queries'])
            random.Random(20261116 + repeat).shuffle(queries)
            for query in queries:
                started = time.perf_counter()
                hits = reader.excerpts(query=query['query'])['chunks']
                measurements.append((time.perf_counter() - started) * 1000)
                ranking = [f"{item['ordinal']}:{item['excerptStartChar'] - item['start_char']}" for item in hits]
                matches &= ranking == expected_rankings[query['id']]
                if repeat == 0:
                    rows.append(ranking_metrics(ranking, query['relevant']))
        return {'scope': 'Real LearningReader.excerpts including read-only MySQL, source batching, index synchronization and BGE embedding; excludes HTTP/MCP transport and LLM',
            'measured_requests': len(measurements), 'rankings_match_snapshot_core': matches,
            'warm_p50_ms': percentile(measurements, .5), 'warm_p95_ms': percentile(measurements, .95),
            **{name: sum(row[name] for row in rows) / len(rows) for name in rows[0]}}
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--queries', type=Path, default=ROOT / 'evals/java_concurrency_queries.json')
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--learner', default='development-default')
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--live-reader', action='store_true', help='Also measure the real read-only MySQL material reader')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error('--repeats must be positive')
    dataset = json.loads(args.queries.read_text(encoding='utf-8'))
    snapshot = json.loads(args.snapshot.read_text(encoding='utf-8')) if args.snapshot else snapshot_material(args.learner)
    workdir = ROOT / 'data/test-runs' / ('resume-eval-' + uuid.uuid4().hex)
    workdir.mkdir(parents=True)
    (workdir / 'private-corpus.json').write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding='utf-8')
    report = evaluate(snapshot, dataset, workdir, args.repeats)
    if args.live_reader:
        report['live_reader'] = evaluate_live_reader(snapshot, dataset, workdir, args.repeats,
                                                     args.learner, report['per_query']['hybrid'])
    report['duration'] = duration_availability()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'metrics': report['metrics'], 'live_reader': report.get('live_reader'), 'duration': report['duration'],
                      'private_workdir': str(workdir)}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
