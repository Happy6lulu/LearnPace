"""Current RRF parent-context evaluation; requires confirmed relevance labels."""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import sys
import time
import uuid
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from scripts.evaluate_resume import ranking_metrics,percentile,fingerprint

def alias(doc,start,end):return f'{doc}:{start}:{end}'

def prepare(directory,learner):
    import sqlalchemy as sa
    from backend.db import database_url,make_engine,schema as t
    from backend.rag_config import settings
    from backend.retrieval_chunks import split_text
    old=json.loads((ROOT/'evals/java_concurrency_queries.json').read_text(encoding='utf-8'))
    snapshots=list((ROOT/'data/test-runs').glob('resume-eval-*/private-corpus.json'))
    frozen=next((json.loads(p.read_text(encoding='utf-8')) for p in snapshots
        if fingerprint(json.loads(p.read_text(encoding='utf-8')))==old['corpus_sha256']),None)
    if frozen is None:raise ValueError('Original frozen source snapshot missing')
    expected=[(c['ordinal'],c['content']) for c in frozen['chunks']]
    engine=make_engine(database_url());matches=[]
    try:
        with engine.connect() as db:
            documents=list(db.execute(sa.select(t.versions.c.id,t.versions.c.text,t.versions.c.filename).where(
                t.versions.c.learner_id==learner)).mappings())
            for document in documents:
                rows=list(db.execute(sa.select(t.version_chunks).where(t.version_chunks.c.version_id==document['id'])
                    .order_by(t.version_chunks.c.ordinal)).mappings())
                if [(c['ordinal'],c['content']) for c in rows]==expected:
                    matches.append((dict(document),{row['ordinal']:dict(row) for row in rows}))
    finally:engine.dispose()
    if len(matches)!=1:raise ValueError(f'Expected one content-identical source for existing labels, found {len(matches)}; new manual labels required')
    doc,chunks=matches[0]
    parent_chars=settings()['parent_chars']
    parents=split_text(doc['text'],max_chars=parent_chars,overlap=0)
    queries=[];review=['# 待人工复核的真实资料查询\n',
        '问题和旧相关原文均来自既有 Agent 标注，尚未人工确认。请逐条核对问题、证据以及映射父块；不能仅确认文件能打开。\n']
    for query in old['queries']:
        expected=set();evidence=[]
        for reference in query['relevant']:
            ordinal,offset=map(int,reference.split(':'));chunk=chunks[ordinal]
            start=chunk['start_char']+offset;end=min(chunk['end_char'],start+old['passage_chars'])
            evidence.append(doc['text'][start:end])
            expected.update(alias(doc['id'],p['start'],p['end']) for p in parents if p['start']<end and p['end']>start)
        queries.append({'id':query['id'],'query':query['query'],'relevant':sorted(expected)})
        review.extend([f"## {query['id']}：{query['query']}\n",'旧标注证据（请确认是否足够回答问题）：\n',
                       '\n\n'.join(evidence)+'\n','待确认的父块：'+', '.join(sorted(expected))+'\n'])
    review.append('# 父块原文\n')
    review.extend(f"## {alias(doc['id'],p['start'],p['end'])}\n\n{p['text']}\n" for p in parents)
    dataset={'name':'knowledge-rerank-human-review-draft','human_confirmed':False,
        'label_source':'Prior agent labels mapped by overlap to new parents; pending human correction/confirmation',
        'parent_chars':parent_chars,'documents':[{'id':doc['id'],'text':doc['text'],'filename':doc['filename']}],
        'queries':queries}
    directory.mkdir(parents=True,exist_ok=True)
    (directory/'dataset.json').write_text(json.dumps(dataset,ensure_ascii=False,indent=2),encoding='utf-8')
    (directory/'review.md').write_text('\n'.join(review),encoding='utf-8')
    print(json.dumps({'queries':len(queries),'parents':len(parents),'review':str(directory/'review.md')},ensure_ascii=False))

def evaluate(dataset_path,output,repeats):
    from sqlalchemy.engine import make_url
    from backend.rag_config import settings
    from backend.rag_parents import ParentStore
    from backend.hybrid_retrieval import search
    from backend.knowledge_rag import finish
    dataset=json.loads(dataset_path.read_text(encoding='utf-8'))
    if not dataset.get('human_confirmed'):raise ValueError('Human relevance review is required before measuring')
    config=settings()
    if dataset['parent_chars']!=config['parent_chars']:raise ValueError('Frozen parent size differs from configuration')
    work=ROOT/'data/test-runs'/('knowledge-evaluation-'+uuid.uuid4().hex);work.mkdir(parents=True,exist_ok=True)
    os.environ['CHROMA_PATH']=str(work.resolve())
    engine=SimpleNamespace(url=make_url('mysql+pymysql://localhost/knowledge_rerank_evaluation'))
    parents=ParentStore(engine,'benchmark','material');items=[];labels={}
    for doc in dataset['documents']:
        for child in parents.children(doc['text'],0,doc['id'],{'version_id':doc['id']}):
            payload={'text':child['text'],'parent_id':child['parent_id'],'version_id':doc['id'],
                'excerptStartChar':child['start'],'excerptEndChar':child['end']}
            items.append((doc['id']+':'+str(child['start']),child['text'],payload))
            parent=parents.get(child['parent_id'])
            labels[parent['parent_id']]=alias(doc['id'],parent['excerptStartChar'],parent['excerptEndChar'])
    ids=[q['id'] for q in dataset['queries']]
    if not ids or len(set(ids))!=len(ids):raise ValueError('Query IDs must be unique')
    for query in dataset['queries']:
        if not query['relevant'] or not set(query['relevant'])<=set(labels.values()):raise ValueError('Unknown relevance label')
    manifest={'dataset_sha256':fingerprint(dataset),'config':config,'python':platform.python_version(),
              'platform':platform.platform(),'repeats':repeats,'queries':len(ids)}
    # No tuning, label edits or source mutation after freezing this manifest.
    (output.parent/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    def run(query):
        start=time.perf_counter()
        batches=[items[i:i+128] for i in range(0,len(items),128)]
        hits=search(engine,'benchmark','material',batches,query,limit=config['candidates'])
        result=finish(query,hits,lambda child:parents.get(child['parent_id']),limit=5)
        elapsed=(time.perf_counter()-start)*1000
        return [labels[p['parent_id']] for p in result['chunks']],elapsed,result['ragStatus']
    print('Frozen labels validated; warming real BGE/Chroma',flush=True)
    _,cold,_=run(dataset['queries'][0]['query'])
    rows=[];timings=[];rankings={};rng=random.Random(20261117)
    for repeat in range(repeats):
        queries=list(dataset['queries']);rng.shuffle(queries)
        for query in queries:
            ranking,elapsed,status=run(query['query'])
            timings.append(elapsed)
            if query['id'] in rankings and rankings[query['id']]!=ranking:
                raise RuntimeError('Unstable ranking across repeats')
            rankings[query['id']]=ranking
            if repeat==0:rows.append({'query_id':query['id'],'ranking':ranking,'ragStatus':status,
                                      **ranking_metrics(ranking,query['relevant'])})
        print(f'Completed repeat {repeat+1}/{repeats}',flush=True)
    metrics={**{key:sum(row[key] for row in rows)/len(rows) for key in ('recall_at_5','mrr_at_5')},
             'warm_p95_ms':percentile(timings,.95),'requests':len(timings)}
    report={'manifest':manifest,'cold_initialization_ms':cold,'metrics':{'rrf':metrics},'per_query':rows,
        'protocol':'Current RRF parent expansion only. Warm core includes BM25, BGE, Chroma synchronization, parent lookup/budget; excludes MySQL, HTTP and LLM. Macro parent Recall/MRR; nearest-rank P95. Historical before/after comparison requires commit a2ba846.'}
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(metrics,indent=2))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare',type=Path)
    parser.add_argument('--learner',default='development-default')
    parser.add_argument('--dataset',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--repeats',type=int,default=3)
    args=parser.parse_args()
    if args.prepare:prepare(args.prepare,args.learner);return
    if not args.dataset or not args.output or args.repeats<1:parser.error('Supply --dataset --output and positive --repeats')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    evaluate(args.dataset,args.output,args.repeats)

if __name__=='__main__':main()
