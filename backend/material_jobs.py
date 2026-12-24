"""MySQL-backed import queue. Each stage is fenced by a live lease token."""
import hashlib
import os
from pathlib import Path
import re
import uuid
from dotenv import dotenv_values
from fastapi import HTTPException
import sqlalchemy as sa
from .db import ROOT, DEFAULT_LEARNER
from .db import schema as t
from .db.store import ArchiveStore, key, rows

MAX_BYTES=500*1024*1024
MAX_ATTEMPTS=3
LEASE_MS=30000

def validate_page_range(extension,start,end):
    if start is None and end is None:return
    if extension!='.pdf':raise HTTPException(422,'只有 PDF 支持按页码选择范围。')
    if type(start) is not int or type(end) is not int or start<1 or end<start or end-start+1>500:
        raise HTTPException(422,'请填写有效的起止页码，每次最多选择 500 页。')

def requires_range(version,job):
    return version['extension']=='.pdf' and job['stage']=='extract' and job['status']=='failed' and any(term in (job['error'] or '') for term in ('15 万','500 页','指定页码'))

def upload_root():
    values={**dotenv_values(ROOT/'.env.local'),**os.environ}
    return Path(values.get('MATERIAL_UPLOAD_DIR') or ROOT/'data'/'imports').resolve()

def file_path(root:Path,file_key:str):
    if not re.fullmatch(r'[a-f0-9]{64}\.bin',file_key): raise ValueError('非法文件标识。')
    root=root.resolve();target=(root/file_key).resolve()
    if target.parent!=root: raise ValueError('文件路径越界。')
    return target

def validate_file(name,data,size=None):
    size=len(data) if size is None else size
    if not name or len(name)>255 or '/' in name or '\\' in name or '\x00' in name:
        raise HTTPException(422,'文件名无效，请使用不含路径的名称。')
    extension=Path(name).suffix.lower()
    if extension not in ('.pdf','.docx','.txt','.md'): raise HTTPException(422,'支持 Word（.docx）、文字 PDF、TXT 和 Markdown。旧版 .doc 请另存为 .docx。')
    if size==0: raise HTTPException(422,'文件为空。')
    if size>MAX_BYTES: raise HTTPException(413,'资料不得超过 500 MB。')
    if extension=='.pdf' and not data.startswith(b'%PDF-'): raise HTTPException(422,'文件内容不是有效 PDF。')
    if extension=='.docx' and not data.startswith(b'PK'): raise HTTPException(422,'文件内容不是有效 DOCX。')
    return extension

class ImportStore:
    def __init__(self,engine,root=None,learner=DEFAULT_LEARNER):
        self.engine,self.root,self.learner=engine,Path(root or upload_root()),learner

    def now(self,db):
        return int(db.execute(sa.text('SELECT UNIX_TIMESTAMP(CURRENT_TIMESTAMP(3))*1000')).scalar_one())

    def submit(self,session_id,submission_id,name,data):
        import io
        return self.submit_stream(session_id,submission_id,name,io.BytesIO(data))

    def submit_stream(self,session_id,submission_id,name,source,page_start=None,page_end=None):
        validate_page_range(Path(name or '').suffix.lower(),page_start,page_end)
        validate_file(name,b'x',1) if Path(name or '').suffix.lower() in ('.txt','.md') else None
        self.root.mkdir(parents=True,exist_ok=True)
        temporary=self.root/(uuid.uuid4().hex+'.part')
        digest=hashlib.sha256();size=0;header=b''
        try:
            with temporary.open('xb') as target:
                while chunk:=source.read(1024*1024):
                    size+=len(chunk)
                    if size>MAX_BYTES:raise HTTPException(413,'资料不得超过 500 MB。')
                    if not header:header=chunk[:8]
                    digest.update(chunk);target.write(chunk)
                target.flush();os.fsync(target.fileno())
            extension=validate_file(name,header,size)
            return self._submit_saved(session_id,submission_id,name,temporary,extension,size,digest.hexdigest(),page_start,page_end)
        finally:
            if temporary.exists():temporary.unlink()

    def _submit_saved(self,session_id,submission_id,name,temporary,extension,size,digest,page_start=None,page_end=None):
        request_hash=key(session_id,name,digest) if page_start is None else key(session_id,name,digest,page_start,page_end)
        jid=key(self.learner,submission_id);file_key=jid+'.bin'
        with self.engine.begin() as db:
            # Serialize admission for this learner, including retries racing with original uploads.
            owner=db.execute(sa.select(t.learners).where(t.learners.c.id==self.learner).with_for_update()).first()
            if not owner or not rows(db,t.conversations,t.conversations.c.id==session_id,t.conversations.c.learner_id==self.learner):
                raise HTTPException(404,'原对话不存在或不属于当前学习者，请先保存对话。')
            old=rows(db,t.import_jobs,t.import_jobs.c.id==jid)
            if old:
                if old[0]['request_hash']!=request_hash: raise HTTPException(409,'同一提交标识不能用于不同文件或会话。')
                return self._public(db,old[0])
            self.root.mkdir(parents=True,exist_ok=True)
            path=file_path(self.root,file_key)
            os.replace(temporary,path)
            now=self.now(db)
            if not rows(db,t.materials,t.materials.c.id==session_id):
                db.execute(t.materials.insert().values(id=session_id,conversation_id=session_id,title='待处理资料',content=''))
            db.execute(t.versions.insert().values(id=jid,learner_id=self.learner,material_id=session_id,origin_session_id=session_id,
                filename=name,extension=extension,file_key=file_key,sha256=digest,size_bytes=size,created_ms=now,page_start=page_start,page_end=page_end))
            db.execute(t.import_jobs.insert().values(id=jid,learner_id=self.learner,version_id=jid,submission_id=submission_id,
                request_hash=request_hash,status='queued',stage='extract',state_version=1,attempts=0,stage_attempts=0,retry_count=0,
                available_ms=now,created_ms=now,updated_ms=now))
            return self._public(db,rows(db,t.import_jobs,t.import_jobs.c.id==jid)[0])

    def _public(self,db,job):
        version=rows(db,t.versions,t.versions.c.id==job['version_id'])[0]
        uses=rows(db,t.material_uses,t.material_uses.c.version_id==version['id'])
        return {'id':job['id'],'materialVersionId':version['id'],'originSessionId':version['origin_session_id'],
            'learningSessionId':uses[0]['conversation_id'] if uses else key('learning',version['id']),
            'filename':version['filename'],'status':job['status'],'stage':job['stage'],'stateVersion':job['state_version'],
            'attempts':job['attempts'],'stageAttempts':job['stage_attempts'],'retryCount':job['retry_count'],
            'error':job['error'],'createdAt':job['created_ms'],'updatedAt':job['updated_ms'],
            'title':version['title'],'summary':version['summary'],'pageStart':version['page_start'],'pageEnd':version['page_end'],
            'rangeRequired':requires_range(version,job),'extension':version['extension']}

    def get(self,jid):
        with self.engine.begin() as db:
            found=rows(db,t.import_jobs,t.import_jobs.c.id==jid,t.import_jobs.c.learner_id==self.learner)
            if not found: raise HTTPException(404,'导入任务不存在。')
            return self._public(db,found[0])

    def list(self,limit=100):
        with self.engine.begin() as db:
            jobs=db.execute(sa.select(t.import_jobs).where(t.import_jobs.c.learner_id==self.learner).order_by(t.import_jobs.c.created_ms.desc(),t.import_jobs.c.id).limit(limit)).mappings()
            return [self._public(db,j) for j in jobs]

    def result(self,jid):
        with self.engine.begin() as db:
            found=rows(db,t.import_jobs,t.import_jobs.c.id==jid,t.import_jobs.c.learner_id==self.learner)
            if not found: raise HTTPException(404,'导入任务不存在。')
            job=found[0]
            if job['status']!='ready': raise HTTPException(409,'资料尚未就绪。')
            version=rows(db,t.versions,t.versions.c.id==job['version_id'])[0]
            chunks=db.execute(sa.select(t.version_chunks).where(t.version_chunks.c.version_id==version['id']).order_by(t.version_chunks.c.ordinal)).mappings()
            return {**self._public(db,job),'source':version['text'],'chunks':[{'id':c['id'],'ordinal':c['ordinal'],'page':c['page'],'section':c['section'],'startChar':c['start_char'],'endChar':c['end_char'],'text':c['content']} for c in chunks]}

    def retry(self,jid,expected_version,page_start=None,page_end=None):
        with self.engine.begin() as db:
            job=db.execute(sa.select(t.import_jobs).where(t.import_jobs.c.id==jid,t.import_jobs.c.learner_id==self.learner).with_for_update()).mappings().first()
            if not job: raise HTTPException(404,'导入任务不存在。')
            # A repeated retry for an old failed generation must not schedule another run.
            if job['state_version']!=expected_version or job['status']!='failed': return self._public(db,job)
            version=rows(db,t.versions,t.versions.c.id==job['version_id'])[0]
            validate_page_range(version['extension'],page_start,page_end)
            if requires_range(version,job) and page_start is None:
                raise HTTPException(422,'全文或所选内容超出限制，请指定更小的 PDF 页码范围后继续。')
            if page_start is not None:
                if job['stage']!='extract' or version['parsed_ms']:
                    raise HTTPException(409,'已解析的资料不能更改范围，请重新上传创建独立资料。')
                db.execute(t.versions.update().where(t.versions.c.id==version['id']).values(page_start=page_start,page_end=page_end))
            now=self.now(db)
            db.execute(t.import_jobs.update().where(t.import_jobs.c.id==jid).values(status='queued',stage_attempts=0,
                retry_count=job['retry_count']+1,state_version=job['state_version']+1,available_ms=now,updated_ms=now,error=None,lease_token=None,lease_until_ms=None))
            return self._public(db,rows(db,t.import_jobs,t.import_jobs.c.id==jid)[0])

    def claim(self):
        with self.engine.begin() as db:
            now=self.now(db)
            eligible=sa.or_(sa.and_(t.import_jobs.c.status=='queued',t.import_jobs.c.available_ms<=now),
                sa.and_(t.import_jobs.c.status.in_(['parsing','summarizing']),t.import_jobs.c.lease_until_ms<=now))
            job=db.execute(sa.select(t.import_jobs).where(eligible,t.import_jobs.c.learner_id==self.learner).order_by(t.import_jobs.c.created_ms,t.import_jobs.c.id).limit(1).with_for_update(skip_locked=True)).mappings().first()
            if not job:return None
            if job['stage_attempts']>=MAX_ATTEMPTS:
                db.execute(t.import_jobs.update().where(t.import_jobs.c.id==job['id']).values(status='failed',error='执行多次中断，自动重试已用尽，可手动重试。',state_version=job['state_version']+1,updated_ms=now,lease_token=None,lease_until_ms=None))
                return None
            token=uuid.uuid4().hex
            db.execute(t.import_jobs.update().where(t.import_jobs.c.id==job['id']).values(status='parsing' if job['stage']=='extract' else 'summarizing',
                attempts=job['attempts']+1,stage_attempts=job['stage_attempts']+1,state_version=job['state_version']+1,
                lease_token=token,lease_until_ms=now+LEASE_MS,updated_ms=now))
            version=rows(db,t.versions,t.versions.c.id==job['version_id'])[0]
            return {**dict(job),'lease_token':token,'stage_attempts':job['stage_attempts']+1,'version':dict(version)}

    def _live(self,db,job):
        now=self.now(db)
        current=db.execute(sa.select(t.import_jobs).where(t.import_jobs.c.id==job['id'],t.import_jobs.c.lease_token==job['lease_token'],
            t.import_jobs.c.status.in_(['parsing','summarizing']),t.import_jobs.c.lease_until_ms>now).with_for_update()).mappings().first()
        return current,now

    def heartbeat(self,job):
        with self.engine.begin() as db:
            current,now=self._live(db,job)
            if not current:return False
            db.execute(t.import_jobs.update().where(t.import_jobs.c.id==job['id']).values(lease_until_ms=now+LEASE_MS))
            return True

    def save_parsed(self,job,parsed):
        with self.engine.begin() as db:
            current,now=self._live(db,job)
            if not current or current['stage']!='extract':return False
            vid=current['version_id']
            if not rows(db,t.versions,t.versions.c.id==vid)[0]['parsed_ms']:
                for i,chunk in enumerate(parsed['chunks']):
                    db.execute(t.version_chunks.insert().values(id=key(vid,i),version_id=vid,ordinal=i,page=chunk.get('page'),section=chunk.get('section'),start_char=chunk['startChar'],end_char=chunk['endChar'],content=chunk['text']))
                db.execute(t.versions.update().where(t.versions.c.id==vid).values(text=parsed['text'],parsed_ms=now))
            db.execute(t.import_jobs.update().where(t.import_jobs.c.id==job['id']).values(stage='summarize',status='queued',stage_attempts=0,
                state_version=current['state_version']+1,error=None,lease_token=None,lease_until_ms=None,available_ms=now,updated_ms=now))
            return True

    def save_summary(self,job,title,summary):
        if not isinstance(title,str) or not 1<=len(title.strip())<=100 or not isinstance(summary,str) or not 1<=len(summary.strip())<=3000:raise ValueError('摘要格式不正确。')
        with self.engine.begin() as db:
            current,now=self._live(db,job)
            if not current or current['stage']!='summarize':return False
            db.execute(t.versions.update().where(t.versions.c.id==current['version_id']).values(title=title,summary=summary,ready_ms=now))
            db.execute(t.import_jobs.update().where(t.import_jobs.c.id==job['id']).values(stage='complete',status='ready',error=None,
                state_version=current['state_version']+1,lease_token=None,lease_until_ms=None,updated_ms=now))
            return True

    def fail(self,job,error,permanent=False):
        with self.engine.begin() as db:
            current,now=self._live(db,job)
            if not current:return False
            exhausted=permanent or current['stage_attempts']>=MAX_ATTEMPTS
            db.execute(t.import_jobs.update().where(t.import_jobs.c.id==job['id']).values(status='failed' if exhausted else 'queued',
                error=error[:500],state_version=current['state_version']+1,lease_token=None,lease_until_ms=None,
                available_ms=now+min(30000,1000*2**current['stage_attempts']),updated_ms=now))
            return True
