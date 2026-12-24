"""Local Chinese embedding primitives, shared by future scoped retrieval adapters."""
from functools import lru_cache
from pathlib import Path
import math
import threading

from fastembed import TextEmbedding
from backend.agent_trace import traced,annotate,token_usage

MODEL_NAME = 'BAAI/bge-small-zh-v1.5'
CACHE_DIR = Path(__file__).resolve().parents[1] / 'data' / 'models'
_lock = threading.Lock()


@lru_cache(maxsize=1)
def _model():
    return TextEmbedding(MODEL_NAME, cache_dir=str(CACHE_DIR), threads=2)


@traced('embedding.encode')
def embed(texts):
    """Encode text with a real embedding model; no keyword fallback."""
    annotate(model=MODEL_NAME,inputCount=len(texts),usage=token_usage(),localModel=True)
    if any(not isinstance(text, str) or not text.strip() for text in texts):
        raise ValueError('向量化文本不能为空。')
    if not texts:
        return []
    with _lock:
        vectors = [vector.tolist() for vector in _model().embed(texts, batch_size=16)]
    if len(vectors) != len(texts) or any(not v or not all(math.isfinite(x) for x in v) for v in vectors):
        raise ValueError('向量模型返回了无效数据。')
    return vectors


def cosine(left, right):
    if not left or len(left) != len(right):
        raise ValueError('向量维度不一致。')
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        raise ValueError('不能比较零向量。')
    return sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)


def rank(query, texts, limit=5, minimum=0.55):
    if not texts:
        return []
    unique = list(dict.fromkeys(texts))
    vectors = embed([query, *unique])
    by_text = dict(zip(unique, vectors[1:]))
    scores = [(i, cosine(vectors[0], by_text[text])) for i, text in enumerate(texts)]
    return sorted((item for item in scores if item[1] >= minimum), key=lambda item: item[1], reverse=True)[:limit]


def cached_scores(engine, learner, kind, items, query_vector):
    """Score a bounded batch; persist only vectors, never source text.

    IDs and content hashes make edits/model upgrades self-healing. Callers must
    supply records selected from the authoritative, learner-scoped tables.
    """
    import hashlib
    import struct
    import sqlalchemy as sa
    from sqlalchemy.dialects.mysql import insert
    from backend.db import schema as t
    from backend.db.store import key
    if not items:return []
    prepared=[]
    for entity,part,text in items:
        identity=key(learner,kind,entity,str(part))
        digest=hashlib.sha256(text.encode('utf-8')).hexdigest()
        prepared.append((identity,entity,part,text,digest))
    with engine.connect() as db:
        stored={row.id:row for row in db.execute(sa.select(t.semantic_vectors).where(
            t.semantic_vectors.c.learner_id==learner,t.semantic_vectors.c.id.in_([p[0] for p in prepared])))}
    missing=[p for p in prepared if p[0] not in stored or stored[p[0]].digest!=p[4] or stored[p[0]].model!=MODEL_NAME]
    generated=embed([p[3] for p in missing]) if missing else []
    new={p[0]:vector for p,vector in zip(missing,generated)}
    if missing:
        with engine.begin() as db:
            for identity,entity,part,text,digest in missing:
                vector=new[identity]
                raw=struct.pack('<%sf' % len(vector),*vector)
                stmt=insert(t.semantic_vectors).values(id=identity,learner_id=learner,kind=kind,entity_id=entity,
                    part=part,digest=digest,model=MODEL_NAME,vector=raw)
                db.execute(stmt.on_duplicate_key_update(digest=stmt.inserted.digest,model=stmt.inserted.model,vector=stmt.inserted.vector))
    result=[]
    for identity,entity,part,text,digest in prepared:
        if identity in new:vector=new[identity]
        else:
            raw=stored[identity].vector
            vector=struct.unpack('<%sf' % (len(raw)//4),raw)
        result.append(cosine(query_vector,vector))
    return result


def invalidate(db,learner,kind,entity):
    """Remove stale derived vectors in the same transaction as a source update."""
    from backend.db import schema as t
    db.execute(t.semantic_vectors.delete().where(t.semantic_vectors.c.learner_id==learner,
        t.semantic_vectors.c.kind==kind,t.semantic_vectors.c.entity_id==entity))


def prune_orphans(engine,learner,kind):
    """Remove vectors whose authoritative record was deleted or made ineligible."""
    import sqlalchemy as sa
    from backend.db import schema as t
    vector=t.semantic_vectors
    if kind=='learning':
        source=t.learning_records
        live=sa.exists(sa.select(source.c.id).where(source.c.id==vector.c.entity_id,source.c.learner_id==learner,
            source.c.eligible==True,source.c.completed==True,source.c.disputed==False,source.c.timing_valid==True))
    elif kind=='arithmetic':
        source=t.completions
        live=sa.exists(sa.select(source.c.id).where(source.c.id==vector.c.entity_id,source.c.learner_id==learner,
            source.c.calibration_eligible==True,source.c.passed==True,source.c.disputed==False,source.c.time_valid==True))
    elif kind=='material':
        source=t.version_chunks
        live=sa.exists(sa.select(source.c.id).select_from(source.join(t.versions,t.versions.c.id==source.c.version_id)).where(
            source.c.id==vector.c.entity_id,t.versions.c.learner_id==learner))
    elif kind=='session-source':
        live=sa.exists(sa.select(t.conversations.c.id).where(t.conversations.c.id==vector.c.entity_id,t.conversations.c.learner_id==learner))
    else:raise ValueError('unknown vector scope')
    with engine.begin() as db:
        db.execute(vector.delete().where(vector.c.learner_id==learner,vector.c.kind==kind,~live))
