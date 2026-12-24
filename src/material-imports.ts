import { createSession } from './conversation';
import { resumeConversation, type Notebook } from './storage';
import type { PageRange } from './page-range';
export type ImportJob = {pageStart?:number|null;pageEnd?:number|null;rangeRequired?:boolean;extension?:string;id:string;materialVersionId:string;originSessionId:string;learningSessionId:string;filename:string;status:'queued'|'parsing'|'summarizing'|'ready'|'failed';stage:string;stateVersion:number;attempts:number;stageAttempts:number;retryCount:number;error:string|null;createdAt:number;updatedAt:number;title:string|null;summary:string|null};
export type MaterialResult = ImportJob & {source:string;chunks:{id:string;ordinal:number;page:number|null;section:string|null;startChar:number;endChar:number;text:string}[]};
export const importLabels={queued:'排队中',parsing:'解析中',summarizing:'生成摘要中',ready:'已就绪',failed:'失败'};
async function request(path='',options:RequestInit={}) {
 const response=await fetch(`/api/imports${path}`,{...options,signal:AbortSignal.timeout(options.body instanceof FormData?600000:60000)});
 const data=await response.json();if(!response.ok)throw new Error(data.error || '资料处理服务暂时不可用，请重试。');return data;
}
export const listImports=async():Promise<ImportJob[]> => (await request()).items;
export const getImportResult=(id:string):Promise<MaterialResult>=>request(`/${encodeURIComponent(id)}/result`);
export const retryImport=(job:ImportJob,range?:PageRange):Promise<ImportJob>=>request(`/${encodeURIComponent(job.id)}/retry`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({stateVersion:job.stateVersion,...range})});
export function submitImport(file:File,sessionId:string,submissionId:string,range?:PageRange):Promise<ImportJob>{
 const body=new FormData();body.append('file',file);body.append('sessionId',sessionId);body.append('submissionId',submissionId);if(range){body.append('pageStart',String(range.pageStart));body.append('pageEnd',String(range.pageEnd));}return request('',{method:'POST',body});
}
export function mergeImportJobs(current:ImportJob[],incoming:ImportJob[]):ImportJob[]{
 const all=new Map(current.map(j=>[j.id,j]));
 for(const job of incoming){const prior=all.get(job.id);if(!prior||job.stateVersion>=prior.stateVersion)all.set(job.id,job);}
 return [...all.values()].sort((a,b)=>b.createdAt-a.createdAt||a.id.localeCompare(b.id));
}
export function activateMaterial(book:Notebook,result:MaterialResult):Notebook{
 if(result.status!=='ready'||!result.source||!result.title)throw new Error('资料尚未就绪。');
 if(book.current.id===result.learningSessionId)return book;
 if(book.archive.some(s=>s.id===result.learningSessionId))return resumeConversation(book,result.learningSessionId);
 const current=createSession({source:result.source,title:result.title,history:book.current.history,priorProfile:book.current.profile});
 current.id=result.learningSessionId;current.materialVersionId=result.materialVersionId;
 current.messages[0].text=`资料已经准备好了。\n\n${result.summary || ''}\n\n你想从哪里开始？也可以让我带着学。`;
 return {version:2,current,archive:[...book.archive,book.current]};
}
