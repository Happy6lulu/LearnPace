from fastapi import APIRouter,File,Form,UploadFile,Request,HTTPException,Query
from pydantic import BaseModel,Field,ConfigDict
from starlette.concurrency import run_in_threadpool
from backend.material_jobs import ImportStore,MAX_BYTES

router=APIRouter(prefix='/api/imports',tags=['资料处理'])
def store_for(request):
    if request.app.state.archive_engine is None:raise HTTPException(503,'未配置 DATABASE_URL，无法保存资料任务。')
    return ImportStore(request.app.state.archive_engine)

@router.post('',status_code=202)
async def submit(request:Request,file:UploadFile=File(...),sessionId:str=Form(...,min_length=1,max_length=64),submissionId:str=Form(...,min_length=1,max_length=100),pageStart:int|None=Form(None),pageEnd:int|None=Form(None)):
    try:
        return await run_in_threadpool(store_for(request).submit_stream,sessionId,submissionId,file.filename,file.file,pageStart,pageEnd)
    except OSError:raise HTTPException(503,'原始文件保存失败，请检查磁盘空间及目录权限。') from None
    finally:await file.close()

@router.get('')
def list_jobs(request:Request,limit:int=Query(100,ge=1,le=100)):
    return {'items':store_for(request).list(limit)}

@router.get('/{job_id}')
def get_job(job_id:str,request:Request):return store_for(request).get(job_id)

@router.get('/{job_id}/result')
def get_result(job_id:str,request:Request):return store_for(request).result(job_id)

class Retry(BaseModel):
    model_config=ConfigDict(extra='forbid')
    stateVersion:int=Field(ge=1,strict=True)
    pageStart:int|None=Field(default=None,ge=1,strict=True)
    pageEnd:int|None=Field(default=None,ge=1,strict=True)

@router.post('/{job_id}/retry')
def retry_job(job_id:str,body:Retry,request:Request):return store_for(request).retry(job_id,body.stateVersion,body.pageStart,body.pageEnd)
