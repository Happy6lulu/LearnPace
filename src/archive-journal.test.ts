import {describe,it,expect,vi} from 'vitest';
import {createSession} from './conversation';
import type {Notebook} from './storage';
import {encodeArchiveJournal,decodeArchiveJournal} from './archive-journal';
import {ArchiveSync,PENDING_KEY,type SaveCommand} from './archive-sync';

const book=():Notebook=>({version:2,current:createSession({source:''}),archive:[]});
function largeBook():Notebook {
 const value=book();
 value.current.profile.evidence=Array.from({length:80},(_,i)=>({id:`e${i}`,sessionId:value.current.id,
  messageId:value.current.messages[0].id,topicId:value.current.topics[0].id,kind:'foundation',
  text:'真实学习记录'.repeat(120),at:1000,disputed:false,strength:'self-report'}));
 value.archive=Array.from({length:59},()=>({...createSession({source:''}),profile:structuredClone(value.current.profile)}));
 return value;
}

describe('lossless archive journal compaction',()=>{
 it('preserves distinct edits with the same record IDs and exact uncertain operation payload',()=>{
  const pendingBook=largeBook(),latest=structuredClone(pendingBook);
  latest.current.profile.evidence[0].text='尚未提交的新内容';latest.current.messages.push({
   id:'new-answer',topicId:latest.current.topics[0].id,role:'user',text:'新回答',at:2000});
  const pending:SaveCommand={revision:7,operationId:'uncertain-operation',mode:'commit',notebook:pendingBook};
  const value={revision:7,pending,latest};
  const encoded=encodeArchiveJournal(value),restored=decodeArchiveJournal(encoded);
  expect(encoded.length).toBeLessThan(JSON.stringify(value).length/5);
  expect(restored).toEqual(value);expect(restored.pending).toEqual(pending);
  restored.latest!.archive[0].profile.evidence[0].text='独立修改';
  expect(restored.latest!.archive[1].profile.evidence[0].text).not.toBe('独立修改');
  expect(restored.pending!.notebook.current.profile.evidence[0].text).not.toBe('独立修改');
 });
 it('reads legacy journals without discarding or changing pending data',()=>{
  const latest=book(),value={revision:2,latest,pending:{revision:2,operationId:'legacy',mode:'commit',notebook:latest}};
  expect(decodeArchiveJournal(JSON.stringify(value))).toEqual(value);
 });
 it('rejects corrupt references rather than restoring a partial notebook',()=>{
  const value=JSON.parse(encodeArchiveJournal({revision:0,latest:book()}));value.books[0].current=999;
  expect(()=>decodeArchiveJournal(JSON.stringify(value))).toThrow('引用损坏');
 });
 it('saves a large shared-history notebook under a five MiB cache quota',async()=>{
  const latest=largeBook(),limit=5*1024*1024;
  expect(JSON.stringify({revision:0,latest,pending:{notebook:latest}}).length*2).toBeGreaterThan(limit);
  const values=new Map<string,string>();
  const cache={getItem:(key:string)=>values.get(key)||null,removeItem:(key:string)=>{values.delete(key);},
   setItem:(key:string,value:string)=>{if(value.length*2>limit)throw new DOMException('quota','QuotaExceededError');values.set(key,value);}};
  const status=vi.fn(),request=vi.fn(async(body?:SaveCommand)=>body?{revision:1}:{revision:0,notebook:latest});
  const sync=new ArchiveSync(cache,status,request);await sync.initialize(latest);
  sync.enqueue(latest);await sync.ensureSaved();
  expect(status).toHaveBeenLastCalledWith('saved');
  expect(request.mock.calls.at(-1)?.[0]?.notebook).toEqual(latest);
  expect(cache.getItem(PENDING_KEY)).toBeNull();
 });
 it('reports an actual quota failure while retaining the previous durable journal',async()=>{
  const latest=book(),values=new Map<string,string>();let full=false;
  const cache={getItem:(key:string)=>values.get(key)||null,removeItem:(key:string)=>{values.delete(key);},
   setItem:(key:string,value:string)=>{if(full)throw new DOMException('quota','QuotaExceededError');values.set(key,value);}};
  const status=vi.fn();const sync=new ArchiveSync(cache,status,async()=>({revision:0,notebook:latest}));
  await sync.initialize(latest);sync.enqueue(latest);const prior=cache.getItem(PENDING_KEY);
  full=true;sync.enqueue({...latest,current:{...latest.current,title:'未保存的新修改'}});
  expect(status).toHaveBeenLastCalledWith('error',expect.stringContaining('缓存容量'));
  expect(cache.getItem(PENDING_KEY)).toBe(prior);
  await expect(sync.ensureSaved()).rejects.toThrow();
 });
});
