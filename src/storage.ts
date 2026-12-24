import {validFlow,applyLearningFlow} from './learning-flow';
import { repairPracticeMismatch } from './practice';
import { syncTimer, type Session } from './conversation';

export type Notebook = { version: 2; current: Session; archive: Session[] };
export const STORAGE_KEY = 'time-agent-conversation-v2';

// Preserve each conversation's independently running timer when switching.
export function resumeConversation(book:Notebook, id:string):Notebook {
  const selected=book.archive.find(s=>s.id===id);
  if(!selected)return book;
  const merge=<T extends {id:string}>(older:T[], newer:T[])=>[...new Map([...older,...newer].map(item=>[item.id,item])).values()];
  return {version:2,current:{...syncTimer(selected),history:merge(selected.history,book.current.history),profile:{evidence:merge(selected.profile.evidence,book.current.profile.evidence)}},archive:[...book.archive.filter(s=>s.id!==id),syncTimer(book.current)]};
}

const strings = (v: unknown): v is string[] => Array.isArray(v) && v.every(x => typeof x === 'string');
const nonnegative = (v: unknown) => typeof v === 'number' && Number.isFinite(v) && v >= 0;
const validRange = (v: any) => v && nonnegative(v.low) && nonnegative(v.high) && v.high >= v.low;
const validStudyTiming = (v:any) => v===undefined || (v && ['foreground-nonwaiting-v1','foreground-including-wait-v2'].includes(v.basis) && ['effectiveSeconds','waitingSeconds','hiddenSeconds','unclassifiedSeconds'].every(k=>nonnegative(v[k])) && typeof v.waiting==='boolean' && typeof v.hidden==='boolean' && (v.uncertain===undefined||typeof v.uncertain==='boolean'));

function validSession(value: unknown): value is Session {
  if (!value || typeof value !== 'object') return false;
  const s = value as Session;
  return s.schema === 2 && typeof s.id === 'string' && typeof s.source === 'string'
    && validStudyTiming(s.studyTiming)
    && typeof s.title === 'string' && typeof s.active === 'boolean' && nonnegative(s.createdAt) && Number.isFinite(s.seconds) && s.seconds >= 0
    && Array.isArray(s.messages) && s.messages.every(m => m && typeof m.text === 'string' && typeof m.id === 'string' && ['user','assistant'].includes(m.role) && nonnegative(m.at) && (m.sources === undefined || (Array.isArray(m.sources) && m.sources.every(x => x && typeof x.path === 'string' && typeof x.url === 'string'))) && (m.evidenceIds === undefined || strings(m.evidenceIds)))
    && Array.isArray(s.topics) && s.topics.length > 0 && s.topics.every(t => t && typeof t.id === 'string' && typeof t.title === 'string' && typeof t.source === 'string' && ['unknown','learning','prompted','verified','needs-verification'].includes(t.status) && nonnegative(t.seconds) && nonnegative(t.base) && nonnegative(t.hints) && strings(t.evidenceIds))
    && Number.isInteger(s.currentTopic) && s.currentTopic >= 0 && s.currentTopic < s.topics.length
    && Array.isArray(s.profile?.evidence) && s.profile.evidence.every(e => e && typeof e.id === 'string' && typeof e.text === 'string' && typeof e.sessionId === 'string' && typeof e.messageId === 'string' && typeof e.topicId === 'string' && typeof e.disputed === 'boolean' && nonnegative(e.at) && ['mastery','misconception','preference','effectiveness','foundation'].includes(e.kind) && ['self-report','observed','verified'].includes(e.strength))
    && Array.isArray(s.history) && s.history.every(h => h && typeof h.id === 'string' && typeof h.title === 'string' && nonnegative(h.seconds) && validRange(h.baseline) && validRange(h.personalized) && strings(h.evidenceIds)) && strings(s.calibrationIds)
    && Array.isArray(s.estimateVersions) && s.estimateVersions.length > 0
    && s.estimateVersions.every(v => v && typeof v.id === 'string' && typeof v.reason === 'string' && validRange(v.remaining) && strings(v.evidenceIds))
    && validRange(s.baseline) && validRange(s.personalized) && Array.isArray(s.corrections) && s.corrections.every(c => c && nonnegative(c.at) && nonnegative(c.before) && nonnegative(c.after))
    && (!s.github || (typeof s.github.repo === 'string' && Array.isArray(s.github.files) && s.github.files.every(f => f && typeof f.path === 'string' && typeof f.content === 'string' && typeof f.url === 'string') && (s.github.candidates === undefined || (Array.isArray(s.github.candidates) && s.github.candidates.every(c => c && typeof c.repo === 'string' && typeof c.url === 'string' && typeof c.description === 'string')))))
    && (!s.task || (typeof s.task.title === 'string' && typeof s.task.goal === 'string' && ['arithmetic','learning'].includes(s.task.kind) && validRange({low:s.task.initialLow,high:s.task.initialHigh})))
    && (!s.practice || (s.task?.kind === 'arithmetic' && nonnegative(s.practice.completed) && nonnegative(s.practice.correct) && nonnegative(s.practice.firstCorrect) && nonnegative(s.practice.lastSeconds) && nonnegative(s.practice.measuredSeconds) && Number.isInteger(s.task.totalUnits) && s.task.totalUnits! > 0 && Number.isInteger(s.task.maxNumber) && s.task.maxNumber! >= 2 && Array.isArray(s.practice.pending) && Array.isArray(s.practice.mistakes) && [...s.practice.pending,...s.practice.mistakes].every(q => q && typeof q.id === 'string' && typeof q.expression === 'string' && Number.isFinite(q.answer)) && Array.isArray(s.practice.records) && s.practice.records.every(r => r && nonnegative(r.count) && nonnegative(r.seconds))));
}

export function restoreNotebook(raw: string | null): Notebook | null {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw);
    if (value.version !== 2 || !validSession(value.current) || !Array.isArray(value.archive) || !value.archive.every(validSession)) return null;
    const all:Session[] = [value.current, ...value.archive];
    const enrich = (session:Session):Session => ({...syncTimer(session.active && !Number.isFinite(session.timerUpdatedAt) ? {...session,active:false} : session),...(!session.active&&session.studyTiming?{studyTiming:{...session.studyTiming,waiting:false,hidden:false,uncertain:session.studyTiming.uncertain||session.studyTiming.waiting||session.studyTiming.hidden}}:{}),history:session.history.map(h=>{
      const owner=all.find(s=>s.id===h.sessionId); const records=owner?.practice?.records;
      if(h.timedAttempts!==undefined || !Array.isArray(records)) return h;
      return {...h,timedAttempts:records.filter(r=>r.seconds>0).reduce((n,r)=>n+r.count,0),totalAttempts:records.reduce((n,r)=>n+r.count,0)};
    })});
    const book:Notebook={version:2,current:repairPracticeMismatch(enrich(value.current)),archive:value.archive.map((s:Session)=>repairPracticeMismatch(enrich(s)))};
    const sessions=[book.current,...book.archive];
    for(const session of sessions)if(validFlow(session.learningFlow))applyLearningFlow(session,session.learningFlow);
    const repairedIds=new Set(sessions.filter(s=>s.practiceRepairs?.length).map(s=>s.id));
    const disputedIds=new Set(sessions.flatMap(s=>s.profile.evidence.filter(e=>repairedIds.has(e.sessionId)&&e.disputed).map(e=>e.id)));
    for(const s of sessions){
      s.profile.evidence=s.profile.evidence.map(e=>disputedIds.has(e.id)?{...e,disputed:true}:e);
      s.history=s.history.map(h=>repairedIds.has(h.sessionId)&&h.at<=(sessions.find(owner=>owner.id===h.sessionId)?.practiceRepairs?.at(-1)?.at||0)?{...h,passed:false,disputed:true,timeValid:false,calibrationEligible:false}:h);
    }
    return book;
  } catch { return null; }
}

// Database recovery never assumes time between browser sessions was active learning.
export function restorePausedNotebook(raw: string | null): Notebook | null {
  if (!raw) return null;
  try {
    const value=JSON.parse(raw);
    for (const session of [value.current,...(Array.isArray(value.archive)?value.archive:[])]) {
      if (session && typeof session==='object') {
        if(session.studyTiming){session.studyTiming={...session.studyTiming,waiting:false,hidden:false,uncertain:session.studyTiming.uncertain||session.active};}
        session.active=false;delete session.timerUpdatedAt;
      }
    }
    return restoreNotebook(JSON.stringify(value));
  } catch { return null; }
}
