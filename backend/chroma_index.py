"""Rebuildable local Chroma indexes; callers supply authoritative scoped batches."""
from functools import lru_cache
from pathlib import Path
import hashlib
import heapq
import json
import os

import chromadb
from chromadb.config import Settings
from filelock import FileLock

from backend import semantic_vectors as vectors
from backend.agent_trace import traced,annotate


def index_path():
    return Path(os.environ.get('CHROMA_PATH') or Path(__file__).resolve().parents[1] / 'data' / 'chroma').resolve()


@lru_cache(maxsize=8)
def client(path):
    return chromadb.PersistentClient(path=path, settings=Settings(anonymized_telemetry=False))


def collection_name(engine, learner, scope):
    # Database identity prevents test/development collisions. Never persist credentials.
    url = engine.url
    identity = [url.drivername, url.host, url.port, url.database, learner, scope, vectors.MODEL_NAME]
    return 'ta-' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:48]


@traced('retrieval.vector_index')
def search(engine, learner, scope, batches, query, limit=5, minimum=0.55, where=None):
    """Synchronize bounded (id, text, payload) batches, then run indexed cosine search.

    Synchronization deliberately finishes before searching: deleted/ineligible rows
    cannot leak through a stale index. Locks cover both sync and query across local
    API/MCP processes. Failures propagate; partial sync is repaired on next query.
    Only identifiers/digests and returned hits are retained in Python memory.
    """
    path = index_path()
    path.mkdir(parents=True, exist_ok=True)
    name = collection_name(engine, learner, scope)
    with FileLock(str(path / (name + '.lock')), timeout=120):
        collection = client(str(path)).get_or_create_collection(
            name, embedding_function=None, configuration={'hnsw': {
                'space': 'cosine', 'ef_construction': 256, 'ef_search': 256, 'max_neighbors': 32}})
        live = set()
        for batch in batches:
            for start in range(0, len(batch), 128):
                items = batch[start:start + 128]
                if not items:
                    continue
                ids = [item[0] for item in items]
                live.update(ids)
                existing = collection.get(ids=ids, include=['metadatas'])
                cached = dict(zip(existing['ids'], existing['metadatas']))
                changed = []
                for identity, text, payload in items:
                    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True)
                    digest = hashlib.sha256((text + '\0' + encoded).encode()).hexdigest()
                    if cached.get(identity, {}).get('digest') != digest:
                        metadata = {'digest': digest, 'payload': encoded}
                        metadata.update({k:payload[k] for k in ('version_id', 'ordinal') if k in payload})
                        changed.append((identity, text, metadata))
                if changed:
                    embeddings = vectors.embed([item[1] for item in changed])
                    collection.upsert(ids=[item[0] for item in changed], embeddings=embeddings,
                                      metadatas=[item[2] for item in changed])
        # Page through IDs without loading vectors or document bodies.
        obsolete = []
        for offset in range(0, collection.count(), 1024):
            obsolete.extend(identity for identity in collection.get(limit=1024, offset=offset, include=[])['ids']
                            if identity not in live)
        for start in range(0, len(obsolete), 128):
            collection.delete(ids=obsolete[start:start + 128])
        if not live:
            return []
        query_vector = vectors.embed([query])[0]
        result = collection.query(query_embeddings=[query_vector], n_results=min(limit, len(live)),
                                  include=['metadatas', 'distances'], where=where)
        hits = [(json.loads(metadata['payload']), 1.0 - distance)
                for metadata, distance in zip(result['metadatas'][0], result['distances'][0])
                if 1.0 - distance >= minimum]
        if hits:
            annotate(exactFallback=False)
            return hits
        # Duplicate/degenerate vectors can disconnect rare neighbors in ANN.
        # Verify an otherwise empty answer against current persisted vectors;
        # never re-embed sources or silently replace a failing Chroma query.
        best = []
        annotate(exactFallback=True)
        for offset in range(0, len(live), 128):
            rows = collection.get(where=where, limit=128, offset=offset, include=['embeddings', 'metadatas'])
            if not rows['ids']:
                break
            for identity, embedding, metadata in zip(rows['ids'], rows['embeddings'], rows['metadatas']):
                score = vectors.cosine(query_vector, embedding.tolist())
                if score < minimum:
                    continue
                entry = (score, identity, metadata['payload'])
                if len(best) < limit:
                    heapq.heappush(best, entry)
                elif entry[:2] > best[0][:2]:
                    heapq.heapreplace(best, entry)
        return [(json.loads(payload), score) for score, _, payload in sorted(best, reverse=True)]
