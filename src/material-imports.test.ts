import {describe,it,expect,vi,afterEach} from 'vitest';
import {activateMaterial,mergeImportJobs,submitImport,retryImport,listImports,type ImportJob,type MaterialResult} from './material-imports';
import {createSession} from './conversation';
import {restoreNotebook,type Notebook} from './storage';
const job=(overrides:Partial<ImportJob>={}):ImportJob=>({id:'job',materialVersionId:'version',originSessionId:'original',learningSessionId:'learning',filename:'notes.md',status:'queued',stage:'extract',stateVersion:1,attempts:0,stageAttempts:0,retryCount:0,error:null,createdAt:1,updatedAt:1,title:null,summary:null,...overrides});
const result=():MaterialResult=>({...job({status:'ready',stage:'complete',stateVersion:5,title:'学习资料',summary:'后台已生成摘要。'}),source:'# 核心概念\n这是足够长的学习原文，用户可以围绕它继续提问。',chunks:[]});
afterEach(()=>vi.unstubAllGlobals());
describe('durable material import UI contract',()=>{
 it('keeps newer ready or retry status when an older poll finishes late',()=>{
  const ready=job({status:'ready',stateVersion:5});expect(mergeImportJobs([ready],[job()])).toEqual([ready]);
  const retry=job({stateVersion:7});expect(mergeImportJobs([retry],[job({status:'failed',stateVersion:6})])).toEqual([retry]);
 });
 it('restores jobs from backend after refresh without depending on browser cache',async()=>{
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response(JSON.stringify({items:[job({status:'summarizing',stateVersion:3})]}))));
  const restored=mergeImportJobs([],await listImports());expect(restored[0].status).toBe('summarizing');
 });
 it('polling updates job state without changing the open conversation',()=>{
  const book:Notebook={version:2,current:createSession({source:''}),archive:[]};const before=structuredClone(book);
  mergeImportJobs([job()],[result()]);expect(book).toEqual(before);
 });
 it('starts learning only on explicit activation and preserves the current chat',()=>{
  const prior=createSession({source:''});const book:Notebook={version:2,current:prior,archive:[]};const active=activateMaterial(book,result());
  expect(active.current.source).toBe(result().source);expect(active.current.materialVersionId).toBe('version');
  expect(active.archive[0]).toBe(prior);expect(book.current).toBe(prior);
  expect(activateMaterial(active,result())).toBe(active);
  expect(restoreNotebook(JSON.stringify(active))?.current.materialVersionId).toBe('version');
 });
 it('opens an existing result session without duplicate conversations after switching',()=>{
  const active=activateMaterial({version:2,current:createSession({source:''}),archive:[]},result());
  const switched:Notebook={version:2,current:createSession({source:''}),archive:[...active.archive,active.current]};
  const resumed=activateMaterial(switched,result());expect(resumed.current.id).toBe('learning');expect(resumed.archive).toHaveLength(2);
  expect(()=>activateMaterial(switched,{...result(),status:'failed'})).toThrow('尚未就绪');
 });
 it('sends the same upload ID for a network retry and the original conversation ID',async()=>{
  const fetcher=vi.fn().mockImplementation(async()=>new Response(JSON.stringify(job())));vi.stubGlobal('fetch',fetcher);
  const file=new File(['enough material text for testing'], 'notes.md');
  await submitImport(file,'original','same-id');await submitImport(file,'original','same-id');
  for(const call of fetcher.mock.calls){const data=call[1].body as FormData;expect(data.get('sessionId')).toBe('original');expect(data.get('submissionId')).toBe('same-id');}
 });
 it('retries the failed generation and reports server errors',async()=>{
  const fetcher=vi.fn().mockResolvedValue(new Response(JSON.stringify({error:'资料归属不匹配'}),{status:404}));vi.stubGlobal('fetch',fetcher);
  await expect(retryImport(job({stateVersion:7,status:'failed'}))).rejects.toThrow('资料归属不匹配');
  expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({stateVersion:7});
 });
});
