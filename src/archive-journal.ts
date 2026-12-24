import type {Notebook} from './storage';
import type {Session,Evidence,Completion} from './conversation';
import type {SaveCommand} from './archive-sync';

export type ArchiveJournal={revision:number;pending?:SaveCommand;latest?:Notebook};
type PackedSession={value:Omit<Session,'profile'|'history'>;profile:Omit<Session['profile'],'evidence'>;evidence:number[];history:number[]};
type PackedBook={version:2;current:number;archive:number[]};

// Shared history/profile occurs in every session, and pending/latest usually
// contain the same notebook. Intern exact values without dropping old versions,
// reordering arrays or changing the payload of an uncertain operation ID.
export function encodeArchiveJournal(journal:ArchiveJournal):string {
 const evidence:Evidence[]=[],history:Completion[]=[],sessions:PackedSession[]=[],books:PackedBook[]=[];
 const evidenceIds=new Map<string,number>(),historyIds=new Map<string,number>(),sessionIds=new Map<string,number>(),bookIds=new Map<string,number>();
 function intern<T>(value:T,values:T[],ids:Map<string,number>):number {
  const key=JSON.stringify(value),prior=ids.get(key);
  if(prior!==undefined)return prior;
  const index=values.length;values.push(value);ids.set(key,index);return index;
 }
 function packSession(session:Session):number {
  const {profile,history:items,...value}=session;
  const {evidence:observations,...profileValue}=profile;
  return intern({value,profile:profileValue,evidence:observations.map(item=>intern(item,evidence,evidenceIds)),
   history:items.map(item=>intern(item,history,historyIds))},sessions,sessionIds);
 }
 function pack(book:Notebook):number {
  return intern({version:2,current:packSession(book.current),archive:book.archive.map(packSession)},books,bookIds);
 }
 return JSON.stringify({format:'time-agent-journal-v2',revision:journal.revision,
  pending:journal.pending?{...journal.pending,notebook:pack(journal.pending.notebook)}:undefined,
  latest:journal.latest?pack(journal.latest):undefined,evidence,history,sessions,books});
}

export function decodeArchiveJournal(raw:string):ArchiveJournal {
 const value=JSON.parse(raw);
 if(!value||typeof value!=='object')throw new Error('待提交记录格式不正确。');
 // Existing journals are read unchanged and upgraded only on the next write.
 if(value.format===undefined)return value as ArchiveJournal;
 if(value.format!=='time-agent-journal-v2')throw new Error('不支持的待提交记录版本。');
 function lookup<T>(values:T[],index:number):T {
  if(!Array.isArray(values)||!Number.isInteger(index)||index<0||index>=values.length)throw new Error('待提交记录引用损坏，请保留完整备份。');
  return structuredClone(values[index]);
 }
 function unpackSession(index:number):Session {
  const session=lookup<PackedSession>(value.sessions,index);
  return {...session.value,profile:{...session.profile,evidence:session.evidence.map(i=>lookup<Evidence>(value.evidence,i))},
   history:session.history.map(i=>lookup<Completion>(value.history,i))};
 }
 function unpack(index:number):Notebook {
  const book=lookup<PackedBook>(value.books,index);
  return {version:book.version,current:unpackSession(book.current),archive:book.archive.map(unpackSession)};
 }
 return {revision:value.revision,pending:value.pending?{...value.pending,notebook:unpack(value.pending.notebook)}:undefined,
  latest:value.latest===undefined?undefined:unpack(value.latest)};
}
