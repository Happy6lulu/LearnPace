import {afterEach,describe,expect,it,vi} from 'vitest';
import {ArchiveSync,PENDING_KEY,businessFingerprint,archiveRequest,type SaveCommand} from './archive-sync';
import {createSession} from './conversation';
import type {Notebook} from './storage';
import {decodeArchiveJournal,encodeArchiveJournal} from './archive-journal';
const book=():Notebook=>({version:2,current:createSession({source:''}),archive:[]});
const memory=()=>{const map=new Map<string,string>();return {getItem:(k:string)=>map.get(k)||null,setItem:(k:string,v:string)=>{map.set(k,v);},removeItem:(k:string)=>{map.delete(k);}};};
afterEach(()=>vi.useRealTimers());

it('explains a timeout without changing or dropping the uncertain save command',async()=>{
 const fetch=vi.spyOn(globalThis,'fetch').mockRejectedValue(new DOMException('signal timed out','TimeoutError'));
 try{await expect(archiveRequest()).rejects.toThrow('保存请求超时');}
 finally{fetch.mockRestore();}
});
describe('MySQL archive transport',()=>{
 it('loads authoritative database state and retains browser data only for migration',async()=>{
  const local=book(),remote=book(),cache=memory();
  const request=vi.fn(async(body?:SaveCommand)=>body?{revision:3}:{revision:2,notebook:remote});
  const sync=new ArchiveSync(cache,vi.fn(),request);
  expect((await sync.initialize(local)).current.id).toBe(remote.current.id);
  expect(request).toHaveBeenCalledTimes(1);
  expect(cache.getItem(PENDING_KEY)).toBeNull();
 });
 it('imports legacy data transactionally then reloads database and reports the result',async()=>{
  const local=book();local.current.source='旧资料';const cache=memory(),status=vi.fn();let migrated=false;
  const request=vi.fn(async(body?:SaveCommand)=>{if(body){expect(body.mode).toBe('import');migrated=true;return {revision:1,added:1};}return {revision:migrated?1:0,notebook:migrated?local:null};});
  expect((await new ArchiveSync(cache,status,request).initialize(local)).current.id).toBe(local.current.id);
  expect(status.mock.calls.some(c=>c[1]?.includes('新增 1'))).toBe(true);
  expect(cache.getItem(PENDING_KEY)).toBeNull();
 });
 it('preserves an uncertain write and retries with exactly the same operation ID and payload',async()=>{
  vi.useFakeTimers();const cache=memory(),status=vi.fn();let fail=true;
  const request=vi.fn(async(body?:SaveCommand)=>{if(!body)return {revision:0,notebook:null};if(fail)throw Error('断线');return {revision:1};});
  const sync=new ArchiveSync(cache,status,request);const local=await sync.initialize(book());
  sync.enqueue(local);await sync.flush();
  const pending=decodeArchiveJournal(cache.getItem(PENDING_KEY)!).pending;
  expect(status).toHaveBeenLastCalledWith('error','断线');fail=false;await sync.retry();
  expect(request.mock.calls.at(-1)?.[0]).toEqual(pending);
  expect(cache.getItem(PENDING_KEY)).toBeNull();
 });
 it('serializes concurrent edits without overwriting the new candidate with an old acknowledgment',async()=>{
  vi.useFakeTimers();const cache=memory();let resolve!:(v:{revision:number})=>void;
  let writes=0;const request=vi.fn(async(body?:SaveCommand)=>{if(!body)return {revision:0,notebook:null};writes++;if(writes===1)return new Promise<{revision:number}>(r=>{resolve=r;});return {revision:2};});
  const sync=new ArchiveSync(cache,vi.fn(),request),first=await sync.initialize(book());
  sync.enqueue(first);const writing=sync.flush();const second=structuredClone(first);second.current.title='新修改';sync.enqueue(second);
  resolve({revision:1});await writing;
  expect(request.mock.calls.at(-1)?.[0]?.notebook.current.title).toBe('新修改');
  expect(request.mock.calls.at(-1)?.[0]?.revision).toBe(1);
 });
 it('recovers pending writes after refresh and never clears a conflict',async()=>{
  const cache=memory(),local=book();const body:SaveCommand={revision:3,operationId:'same-retry',mode:'commit',notebook:local};
  cache.setItem(PENDING_KEY,JSON.stringify({pending:body,latest:local,revision:3}));
  const request=vi.fn(async()=>{throw Object.assign(Error('版本冲突'),{conflict:true});});const status=vi.fn();
  await expect(new ArchiveSync(cache,status,request).initialize(book())).rejects.toThrow('版本冲突');
  expect(status).toHaveBeenLastCalledWith('conflict','版本冲突');expect(cache.getItem(PENDING_KEY)).not.toBeNull();
 });
 it('does not treat display ticks as business writes',()=>{
  const a=book(),b=structuredClone(a);b.current.seconds+=1;b.current.topics[0].seconds+=1;b.current.timerUpdatedAt=123;
  expect(businessFingerprint(a)).toBe(businessFingerprint(b));b.current.active=true;expect(businessFingerprint(a)).not.toBe(businessFingerprint(b));
 });
});

it.each(['legacy','compact'])('replays an uncertain committed write before newer edits after refresh (%s)',async format=>{
 const cache=memory(),original=book(),latest=structuredClone(original);latest.current.title='刷新前的新修改';
 const pending:SaveCommand={revision:3,operationId:'uncertain-response',mode:'commit',notebook:original};
 const journal={pending,latest,revision:3};
 cache.setItem(PENDING_KEY,format==='compact'?encodeArchiveJournal(journal):JSON.stringify(journal));
 let writes=0;
 const request=vi.fn(async(body?:SaveCommand)=>{
  if(!body)return {revision:5,notebook:latest};
  writes++;
  if(writes===1){expect(body).toEqual(pending);return {revision:4};}
  expect(body.revision).toBe(4);expect(body.notebook.current.title).toBe('刷新前的新修改');return {revision:5};
 });
 const restored=await new ArchiveSync(cache,vi.fn(),request).initialize(book());
 expect(restored.current.title).toBe(latest.current.title);
 expect(cache.getItem(PENDING_KEY)).toBeNull();
});

it('waits for an already running archive write before allowing a file submission',async()=>{
 vi.useFakeTimers();const cache=memory();let release!:(r:{revision:number})=>void;
 const request=vi.fn(async(body?:SaveCommand)=>body?new Promise<{revision:number}>(resolve=>{release=resolve;}):{revision:0,notebook:null});
 const sync=new ArchiveSync(cache,vi.fn(),request);const local=await sync.initialize(book());sync.enqueue(local);
 const writing=sync.flush();let finished=false;const barrier=sync.ensureSaved().then(()=>{finished=true;});
 await Promise.resolve();expect(finished).toBe(false);release({revision:1});await writing;await barrier;
 expect(finished).toBe(true);
});

it('recovers a conflict without requiring the user to export or overwrite the database',async()=>{
 const cache=memory(),original=book();let fail=true;
 const recovered=book();recovered.archive=[original.current];
 const request=vi.fn(async(body?:SaveCommand)=>{
  if(body?.recovery)return {revision:3,notebook:recovered,recoveredId:recovered.current.id};
  if(!body)return {revision:0,notebook:null};
  if(fail)throw Object.assign(Error('初始预测不能覆盖'),{conflict:true});
  return {revision:4};
 });
 const sync=new ArchiveSync(cache,vi.fn(),request);await sync.initialize(original);sync.enqueue(original);await sync.flush();
 const result=await sync.recover();expect(result.current.id).toBe(recovered.current.id);expect(cache.getItem(PENDING_KEY)).toBeNull();
});


it('drains an edit queued during the final save acknowledgment before allowing a request',async()=>{
 const cache=memory(),first=book(),second=structuredClone(first);second.current.title='保存时的新修改';
 let writes=0,queue=false;let sync:ArchiveSync;
 const request=vi.fn(async(body?:SaveCommand)=>body?{revision:++writes}:{revision:0,notebook:null});
 sync=new ArchiveSync(cache,(status)=>{if(status==='saved'&&queue){queue=false;sync.enqueue(second);}},request);
 await sync.initialize(first);sync.enqueue(first);queue=true;await sync.ensureSaved();
 expect(writes).toBe(2);expect(request.mock.calls.at(-1)?.[0]?.notebook.current.title).toBe('保存时的新修改');
 expect(cache.getItem(PENDING_KEY)).toBeNull();
});
