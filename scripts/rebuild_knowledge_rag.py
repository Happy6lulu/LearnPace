"""Rebuild disposable knowledge parent/child indexes without deleting originals."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def main():
    from backend.db import database_url,make_engine
    from backend.mcp_server import LearningReader
    parser=argparse.ArgumentParser()
    parser.add_argument('--learner',required=True,help='Explicit local learner ID')
    parser.add_argument('--version',help='Optional version to restrict returned scope; sync covers owned data')
    args=parser.parse_args()
    url=database_url()
    if not url:raise SystemExit('DATABASE_URL is required')
    engine=make_engine(url)
    try:
        if args.version:
            import sqlalchemy as sa
            from backend.db import schema as t
            with engine.connect() as db:
                exists=db.execute(sa.select(t.versions.c.id).where(t.versions.c.id==args.version,t.versions.c.learner_id==args.learner)).first()
            if not exists:raise SystemExit('Version not found for this learner')
        result=LearningReader(engine,args.learner).excerpts(version_id=args.version,
            query='资料索引重建',rebuild=True)
        print(json.dumps(result,ensure_ascii=False))
    finally:engine.dispose()

if __name__=='__main__':main()
