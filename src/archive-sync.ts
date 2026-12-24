import { restoreNotebook, resumeConversation, type Notebook } from './storage';
import {encodeArchiveJournal,decodeArchiveJournal} from './archive-journal';
export const PENDING_KEY = 'time-agent-mysql-pending-v1';
export type SaveCommand = { revision:number; operationId:string; mode:'commit'|'import'; notebook:Notebook; recovery?:boolean };
export type Status = 'loading'|'saved'|'saving'|'error'|'conflict';
export async function archiveRequest(body?: SaveCommand): Promise<{revision:number;notebook?:Notebook|null;added?:number;recoveredId?:string}> {
  let response:Response;
  try{response=await fetch(body?.recovery?'/api/archive/recover':'/api/archive',{method:body?'POST':'GET',headers:{'Content-Type':'application/json'},...(body?{body:JSON.stringify(body.recovery?{revision:body.revision,operationId:body.operationId,notebook:body.notebook}:body)}:{}),signal:AbortSignal.timeout(20000)});}
  catch(error){
    if(['TimeoutError','AbortError'].includes((error as {name?:string})?.name||''))throw new Error('学习记录保存请求超时，待提交内容仍保留在本机；请点重试，无需反复恢复记录。');
    throw error;
  }
  const data=await response.json();
  if(!response.ok)throw Object.assign(new Error(data.error || 'MySQL 请求失败。'),{conflict:response.status===409});
  return data;
}
export class ArchiveSync {
  private revision=0;
  private latest?:Notebook;
  private pending?:SaveCommand;
  private writing=false;
  private inFlight?:Promise<void>;
  private blocked=false;
  private timer?:ReturnType<typeof setTimeout>;
  constructor(private cache:Pick<Storage,'getItem'|'setItem'|'removeItem'>,private status:(s:Status,message?:string)=>void,private request=archiveRequest){}
  private journal(){
    try{this.cache.setItem(PENDING_KEY,encodeArchiveJournal({pending:this.pending,latest:this.latest,revision:this.revision}));}
    catch(error){
      if((error as {name?:string})?.name==='QuotaExceededError')throw new Error('本机待保存记录超过浏览器缓存容量，尚未保存的新内容仍在当前页面；请先下载完整备份，勿清空缓存。');
      throw error;
    }
  }
  private fail(e:unknown){this.blocked=true;this.status((e as {conflict?:boolean}).conflict?'conflict':'error',e instanceof Error?e.message:'保存失败。');}
  async initialize(legacy:Notebook):Promise<Notebook>{
    this.status('loading');
    try{
      const raw=this.cache.getItem(PENDING_KEY);
      if(raw){
        const journal=decodeArchiveJournal(raw);
        if(!restoreNotebook(JSON.stringify(journal.latest)))throw new Error('待提交数据损坏，请先导出本机档案。');
        this.latest=journal.latest;this.pending=journal.pending;
        const importOnly=this.pending?.mode==='import';
        if(this.pending){const ack=await this.request(this.pending);this.revision=ack.revision;this.pending=undefined;this.journal();}
        else this.revision=journal.revision ?? 0;
        if(!importOnly){
          this.pending={revision:this.revision,operationId:crypto.randomUUID(),mode:'commit',notebook:this.latest!};this.journal();
          const ack=await this.request(this.pending);this.revision=ack.revision;
        }
        this.pending=undefined;this.cache.removeItem(PENDING_KEY);
      }
      let remote=await this.request();this.revision=remote.revision;
      const legacySessions=[legacy.current,...legacy.archive];
      const remoteIds=new Set(remote.notebook?[remote.notebook.current.id,...remote.notebook.archive.map(s=>s.id)]:[]);
      const missing=legacySessions.some(s=>!remoteIds.has(s.id)&&(s.messages.length>1||s.source||s.task));
      if(missing){
        this.pending={revision:this.revision,operationId:crypto.randomUUID(),mode:'import',notebook:legacy};this.latest=legacy;this.journal();
        const ack=await this.request(this.pending);this.revision=ack.revision;this.pending=undefined;this.cache.removeItem(PENDING_KEY);
        this.status('loading',`旧档案迁移成功，新增 ${ack.added || 0} 段对话；旧浏览器数据保留。`);
        remote=await this.request();
      }
      const restored=remote.notebook?restoreNotebook(JSON.stringify(remote.notebook)):legacy;
      if(!restored)throw new Error('数据库档案校验失败。');
      this.revision=remote.revision;this.latest=restored;this.status('saved');return restored;
    }catch(e){this.fail(e);throw e;}
  }
  enqueue(book:Notebook){
    this.latest=book;
    try{this.journal();}catch(e){this.fail(e);return;}
    clearTimeout(this.timer);
    if(!this.writing&&!this.blocked)this.timer=setTimeout(()=>{void this.flush();},300);
  }
  flush():Promise<void>{
    if(this.inFlight)return this.inFlight;
    this.inFlight=this.write().finally(()=>{this.inFlight=undefined;});
    return this.inFlight;
  }
  async ensureSaved(){
    while(!this.blocked && (this.pending || this.latest || this.inFlight)) await this.flush();
    if(this.blocked||this.pending||this.latest)throw new Error('对话尚未保存，请先重试数据库同步。');
  }
  private async write(){
    if(this.writing||this.blocked||!this.latest)return;
    clearTimeout(this.timer);this.writing=true;this.status('saving');
    try{
      while(this.latest){
        const candidate:Notebook=this.latest;
        this.pending=this.pending || {revision:this.revision,operationId:crypto.randomUUID(),mode:'commit',notebook:candidate};
        this.journal();
        const ack=await this.request(this.pending);this.revision=ack.revision;
        const sent:Notebook=this.pending.notebook;this.pending=undefined;
        if(this.latest===sent){this.latest=undefined;this.cache.removeItem(PENDING_KEY);break;}
        this.journal();
      }
      this.status('saved');
    }catch(e){this.fail(e);}finally{this.writing=false;}
  }
  async recover():Promise<Notebook>{
    clearTimeout(this.timer);
    if(this.inFlight)await this.inFlight;
    const raw=this.cache.getItem(PENDING_KEY);
    const cached=raw?decodeArchiveJournal(raw):undefined;
    const latest=this.latest||cached?.latest;
    if(!latest)throw new Error('没有待恢复记录。');
    const command:SaveCommand={revision:this.revision,operationId:crypto.randomUUID(),mode:'commit',notebook:latest,recovery:true};
    this.status('saving');
    const result=await this.request(command);
    const restored=restoreNotebook(JSON.stringify(result.notebook));
    if(!restored||!result.recoveredId)throw new Error('恢复结果不完整。');
    const book=resumeConversation(restored,result.recoveredId);
    this.revision=result.revision;this.pending=undefined;this.latest=undefined;this.blocked=false;
    this.cache.removeItem(PENDING_KEY);this.status('saved');return book;
  }
  retry(){this.blocked=false;return this.flush();}
}
// Display ticks do not submit business state. Active timing is checkpointed every 15 seconds.
export function businessFingerprint(book:Notebook){
  return JSON.stringify(book, (key,value)=>['seconds','timerUpdatedAt','effectiveSeconds','waitingSeconds','hiddenSeconds','unclassifiedSeconds'].includes(key)?undefined:value);
}
