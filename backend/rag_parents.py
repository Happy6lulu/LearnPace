"""Disposable scoped parent-block cache next to the existing Chroma data."""
import hashlib
import json
import sqlite3
from backend.chroma_index import index_path,collection_name
from backend.retrieval_chunks import split_text
from backend.rag_config import settings

def connection():
    root=index_path();root.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(root/'knowledge_parents.sqlite3',timeout=15)
    db.execute('CREATE TABLE IF NOT EXISTS parents (scope TEXT NOT NULL,id TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(scope,id))')
    return db

class ParentStore:
    def __init__(self,engine,learner,scope):
        self.scope=collection_name(engine,learner,'parents:'+scope)

    def children(self,text,base,group,metadata):
        children=[];parents=[]
        for parent in split_text(text,max_chars=settings()['parent_chars'],overlap=0):
            identity=hashlib.sha256(json.dumps([self.scope,group,base+parent['start'],parent['text']],ensure_ascii=False).encode()).hexdigest()
            payload=metadata|{'parent_id':identity,'text':parent['text'],
                'start_char':base+parent['start'],'end_char':base+parent['end'],
                'excerptStartChar':base+parent['start'],'excerptEndChar':base+parent['end']}
            parents.append((self.scope,identity,json.dumps(payload,ensure_ascii=False)))
            for child in split_text(parent['text']):
                start=base+parent['start']+child['start']
                children.append({'text':child['text'],'start':start,'end':start+len(child['text']),
                                 'parent_id':identity})
        db=connection()
        try:
            with db:db.executemany('INSERT OR REPLACE INTO parents VALUES (?,?,?)',parents)
        finally:db.close()
        return children

    def get(self,identity):
        db=connection()
        try:row=db.execute('SELECT payload FROM parents WHERE scope=? AND id=?',(self.scope,identity)).fetchone()
        finally:db.close()
        return json.loads(row[0]) if row else None
