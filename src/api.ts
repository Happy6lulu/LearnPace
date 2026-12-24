import { streamChat } from './chat-stream';
import type { ModelReply, Session } from './conversation';
import { learningReferences } from './learning-memory';
async function post(path: string, body: unknown) {
 let response: Response;
 try { response = await fetch(`/api/${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: AbortSignal.timeout(240000) }); }
 catch (e) { throw new Error(e instanceof Error && /Timeout|Abort/.test(e.name) ? '回复超时，请点击重试。' : '暂时无法连接服务，请检查连接后重试。'); }
 let data;
 try { data = await response.json(); }
 catch { throw new Error('服务返回不完整，请点击重试。'); }
 if (!data || typeof data !== 'object') throw new Error('服务返回不完整，请点击重试。');
 if (!response.ok) throw new Error(data.error || '请求失败，请重试。');
 return data;
}
export async function summarize(source: string): Promise<{title:string;summary:string}> { return post('summarize', {source}); }
export async function chat(session: Session, text: string, archive: Session[] = [], onPreview?: (text:string)=>void, requestId:string=crypto.randomUUID()): Promise<ModelReply> {
 const latest=session.estimateVersions.at(-1);
 const references=learningReferences(session,text,archive);
 const request = (body:unknown) => onPreview ? streamChat(body,onPreview) : post('chat',body);
 const data = await request( { source:session.source, context:{sessionId:session.id,requestId,curriculum:session.curriculum||null,learningReferences:references,task:session.task || null,github:session.github || null,timing:{usedSeconds:session.seconds,study:session.studyTiming||null,latest:latest ? {remaining:latest.remaining,reason:latest.reason} : null},practice:session.practice ? {completed:session.practice.completed,firstCorrect:session.practice.firstCorrect,mistakes:session.practice.mistakes.length}:null,topic:session.topics[session.currentTopic],profile:{evidence:session.profile.evidence.filter(e=>!e.disputed&&(e.topicId===session.topics[session.currentTopic].id||e.kind==='preference')).slice(-8)},pendingCheck:session.pendingCheck}, messages:[...session.messages.slice(-12).map(m=>({role:m.role,content:m.text})),{role:'user',content:text}] });
 if (references.length) data.learningReference = references.map(r => r.title).join('、');
 if (typeof data.reply !== 'string' || !data.reply.trim()) throw new Error('暂时没有收到完整回复，请点击重试。');
 return data;
}
