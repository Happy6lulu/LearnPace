import {applyLearningFlow,validFlow,type LearningFlow} from './learning-flow';
import type { DifficultyStats } from './estimate-quality';
import { initializeTask, introduction, type TaskPlan, type Practice } from './practice';
import { allocateStudyTime, initialStudyTiming, type StudyTiming } from './study-timing';
export type Curriculum = {goal:string;steps:{title:string;goal:string;prerequisites:string[];criteria:string[]}[]};
export type AgentRole = 'teacher'|'planner'|'assessor'|'forecaster';
export type Assessment = {checkId:string;topicId:string;status:'passed'|'needs-review'|'prompted';coverage:number;criticalError:boolean;basis:'source'|'model-generated';feedback:string;items:{index:number;met:boolean;quote:string;reason:string}[];prerequisiteGap?:{prerequisite:string;quote:string;reason:string}|null};
export type AgentCheck = {id:string;topicId:string;question:string;hinted:boolean};
export type Mastery = 'unknown' | 'learning' | 'prompted' | 'verified' | 'needs-verification';
export type Range = { low: number; high: number };
export type Message = { agentRole?:AgentRole|null;runId?:string|null;assessment?:Assessment;id: string; role: 'user' | 'assistant'; text: string; topicId: string; at: number; provider?: string; source?: string; evidenceIds?: string[]; sources?: {path:string;url:string}[] };
export type Evidence = { id: string; sessionId: string; messageId: string; topicId: string; kind: 'mastery' | 'misconception' | 'preference' | 'effectiveness' | 'foundation'; text: string; at: number; disputed: boolean; strength: 'self-report' | 'observed' | 'verified' };
export type LearnerProfile = { evidence: Evidence[] };
export type Topic = { id: string; title: string; source: string; status: Mastery; seconds: number; base: number; skipped: boolean; hints: number; evidenceIds: string[] };
export type EstimateVersion = { id: string; at: number; usedSeconds: number; remaining: Range; reason: string; evidenceIds: string[]; calculation?: {timedCount:number;seconds:number;rate:number;remaining:number;mistakes:number} };
export type Completion = { learnerId?:string; difficulty?:DifficultyStats; algorithmVersion?:string; calibrationEligible?:boolean; id: string; sessionId: string; topicId: string; title: string; signature?:string; timedAttempts?:number; totalAttempts?:number; seconds: number; baseline: Range; personalized: Range; at: number; passed: boolean; disputed: boolean; timeValid?: boolean; evidenceIds: string[] };
export type DurationForecast={low:number;high:number;sampleCount:number;basis:'personal-history'|'model-initial';reason:string;timingBasis:string};
export type Session = {
 durationForecast?:DurationForecast;
 learningFlow?:LearningFlow;
 studyTiming?:StudyTiming;
 curriculum?:Curriculum;
 learnerId?:string; arithmeticStats?:DifficultyStats;
 materialVersionId?: string;
 practiceRepairs?: {at:number;throughMessage:number;reason:string;previous:Practice}[];
 schema: 2; id: string; createdAt: number; title: string; source: string; isSample: boolean;
 messages: Message[]; topics: Topic[]; currentTopic: number; profile: LearnerProfile;
 baseline: Range; personalized: Range; estimateVersions: EstimateVersion[];
 history: Completion[]; calibrationIds: string[]; active: boolean; seconds: number;
 timerStarted?: boolean; timerUpdatedAt?: number;
 pendingCheck: { id?:string;question?:string;topicId: string; hinted: boolean; variant: number } | null;
 corrections: { at: number; before: number; after: number }[];
 task?: TaskPlan;
 practice?: Practice;
 github?: {repo:string;files:{repo:string;path:string;url:string;content:string;truncated:boolean}[];candidates?:{repo:string;description:string;url:string}[]};
};
export type SessionOptions = { source?: string; title?: string; history?: Completion[]; priorProfile?: LearnerProfile; now?: number };
export const DEFAULT_SOURCE = `# HashMap：从哈希到查找
## 哈希值与数组下标
哈希值由键的 hashCode 等信息计算得到。数组下标由哈希值进一步映射而来，受数组容量限制。不同的哈希值也可能映射到同一个数组下标。
## 为什么会发生哈希冲突
键的可能取值很多，而数组槽位有限。不同键可能落入同一槽位，这就是哈希冲突。同一个槽位不代表键相同，也不代表一定覆盖原来的值。
## 如何区分同一槽位中的键
HashMap 查找键时，会在定位槽位后进一步比较哈希及键的相等性（equals）。不同键可以共存；只有判定为相同键时，put 才更新原来的值。`;
export const MASTERY_LABELS: Record<Mastery, string> = { unknown: '未判断', learning: '学习中', prompted: '提示下理解', verified: '已验证掌握', 'needs-verification': '待重新验证' };

const uid = () => crypto.randomUUID();
const hash = (value: string) => { let n = 2166136261; for (const c of value) n = Math.imul(n ^ c.charCodeAt(0), 16777619); return (n >>> 0).toString(16); };
const copy = (state: Session): Session => structuredClone(state);

export function createSession(options: SessionOptions = {}): Session {
 const now = options.now ?? Date.now();
 const source = options.source === undefined ? DEFAULT_SOURCE : options.source.trim();
 const isSample = source === DEFAULT_SOURCE;
 const sections = source.split(/^#{1,6}\s+/m).map(s => s.trim()).filter(Boolean);
 const bodies = sections.filter(s => s.includes('\n'));
 const topics: Topic[] = (bodies.length ? bodies : [`资料中的核心内容\n${source}`]).slice(0, 8).map((s, i) => {
  const [title, ...rest] = s.split('\n'); const body = rest.join('\n').trim();
  const id = isSample ? ['hash-index', 'collision', 'key-equality'][i] : `source-${hash(title + body)}`;
  const previous = options.priorProfile?.evidence.some(e => e.topicId === id && e.kind === 'mastery' && e.strength === 'verified' && !e.disputed);
  return { id, title, source: body, status: previous ? 'needs-verification' : 'unknown', seconds: 0, base: 0, skipped: false, hints: 0, evidenceIds: [] };
 });
 const history = structuredClone(options.history || []);
 const baseline = {low:0,high:0};
 const personalized = {low:0,high:0};
 const calibrationIds:string[] = [];
 const reason = '提出学习目标后由模型预测耗时。';
 const state: Session = { schema: 2, learnerId:'development-default', id: uid(), createdAt: now, title: options.title || (isSample ? '理解 HashMap，先从一个问题开始' : '围绕这份资料聊一聊'), source, isSample, messages: [], topics, currentTopic: 0, profile: structuredClone(options.priorProfile || { evidence: [] }), baseline, personalized, estimateVersions: [{ id: uid(), at: now, usedSeconds: 0, remaining: personalized, reason, evidenceIds: [] }], history, calibrationIds, active: false, seconds: 0, pendingCheck: null, corrections: [] };
 state.studyTiming=initialStudyTiming();
 if (!source) {
  state.title = options.title || '新对话';
  state.topics = [{ id: `unscoped-${state.id}`, title: '待明确学习目标', source: '', status: 'unknown', seconds: 0, base: 0, skipped: false, hints: 0, evidenceIds: [] }];
  state.baseline = { low: 0, high: 0 };
  state.personalized = { low: 0, high: 0 };
  state.calibrationIds = [];
  state.estimateVersions = [{ id: uid(), at: now, usedSeconds: 0, remaining: { low: 0, high: 0 }, reason: '先聊聊你的目标，信息足够后再估时，无需上传资料。', evidenceIds: [] }];
  append(state, 'assistant', '你好，今天想学什么，或想完成什么任务？可以顺便说说你目前的基础：熟练、接触过，还是刚开始。不确定也没关系，直接说任务，之后可以摸底。', now);
  return state;
 }
 const remembered = state.profile.evidence.filter(e => !e.disputed).length;
 append(state, 'assistant', isSample
  ? `你好，我们就像平时聊天一样学。你可以直接问“为什么会发生哈希冲突？”，也可以让我从头带你学。\n\n这次先以能独立解释 HashMap 的三个核心概念为目标，耗时会由模型结合任务预测。我们会在理解得到验证、或确认需要补充基础时再调整。${remembered ? `\n\n我保留了之前 ${remembered} 条带依据的学习观察，历史掌握情况仍会在这次对话中复核。` : '\n\n现在我还不够了解你。我们从一个问题开始，不急着给你下结论。'}`
  : `我已经读入这份资料，先围绕“${topics[0].title}”开始。你可以让我摘出原文、调整讲解形式，或记录你的理解和教学偏好。\n\n当前是演示模式：自定义资料支持原文引用与对话记录，开放式语义答疑和掌握判断需要接入真实模型；我不会把关键词命中当作你已经掌握。耗时会由模型结合任务预测。`, now);
 return state;
}

function append(state: Session, role: Message['role'], text: string, now: number, source?: string, evidenceIds?: string[]) {
 const message: Message = { id: uid(), role, text, topicId: state.topics[state.currentTopic].id, at: now, ...(source ? { source } : {}), ...(evidenceIds?.length ? { evidenceIds } : {}) };
 state.messages.push(message); return message;
}

function observe(state: Session, message: Message, kind: Evidence['kind'], text: string, strength: Evidence['strength']) {
 const evidence: Evidence = { id: uid(), sessionId: state.id, messageId: message.id, topicId: message.topicId, kind, text, at: message.at, disputed: false, strength };
 state.profile.evidence.push(evidence);
 state.topics[state.currentTopic].evidenceIds.push(evidence.id);
 return evidence;
}

function revise(_state: Session, _reason: string, _evidenceIds: string[], _now: number) {}

function completeTopic(state: Session, topic: Topic, evidence: Evidence, now: number) {
 const existing = state.history.find(h => h.sessionId === state.id && h.topicId === topic.id);
 const completion: Completion = { id: existing?.id || uid(), sessionId: state.id, topicId: topic.id, title: topic.title, seconds: topic.seconds, baseline: {...state.baseline}, personalized: {...state.personalized}, at: now, passed: true, disputed: false, evidenceIds: [evidence.id] };
 state.history = [...state.history.filter(h => h.id !== completion.id), completion];
}

export function syncTimer(state: Session, now = Date.now()): Session {
 if (!state.active || !Number.isFinite(state.timerUpdatedAt)) return state;
 const delta = Math.max(0, (now - state.timerUpdatedAt!) / 1000);
 const next = structuredClone(state);
 next.seconds += delta;
 next.studyTiming=allocateStudyTime(state.studyTiming,delta,state.seconds);
 next.topics[next.currentTopic].seconds += delta;
 next.timerUpdatedAt = now;
 return next;
}
export function setActive(state: Session, active: boolean, now = Date.now()): Session {
 const synced = syncTimer(state, now);
 return {...synced, active, timerStarted:true, timerUpdatedAt:active ? now : undefined};
}
export function setStudyMode(state:Session,mode:Partial<Pick<StudyTiming,'waiting'|'hidden'>>,now=Date.now()):Session {
 const next=syncTimer(state,now);
 return {...next,studyTiming:{...(next.studyTiming||initialStudyTiming(next.seconds)),...mode}};
}
export function startOnFirstQuestion(state: Session, now = Date.now()): Session {
 if (state.timerStarted || state.messages.some(m => m.role === 'user')) return state;
 return setActive(state, true, now);
}
export function addStudySeconds(state: Session, seconds: number): Session {
 if (!state.active || !Number.isFinite(seconds) || seconds <= 0) return state;
 const next = copy(state); const delta = Math.min(seconds, 60);
 next.studyTiming=allocateStudyTime(state.studyTiming,delta,state.seconds);
 next.seconds += delta; next.topics[next.currentTopic].seconds += delta;
 return next;
}

export function correctTime(state: Session, totalSeconds: number, now = Date.now()): Session {
 if (!Number.isFinite(totalSeconds) || totalSeconds < 0) return state;
 const next = copy(state); const target = Math.round(totalSeconds);
 next.studyTiming={...(next.studyTiming||initialStudyTiming(next.seconds)),uncertain:true};
 next.corrections.push({ at: now, before: next.seconds, after: target });
 if (next.practice) {
  next.practice.timingAdjusted = true;
  next.practice.records = [];
  next.practice.measuredSeconds = 0;
  next.practice.lastSeconds = target;
  next.seconds = target; next.topics[0].seconds = target;
  next.history = next.history.map(h => h.sessionId === next.id ? {...h,timeValid:false} : h);
  next.estimateVersions.push({...next.estimateVersions.at(-1)!,id:uid(),at:now,usedSeconds:target,reason:'你修正了总耗时，无法再确定此前各组用时。保留原预测，后续按新一组有效作答重新估计；本任务耗时样本暂停用于跨次校准。'});
  return next;
 }
 const timed = next.topics.filter(t => t.seconds > 0);
 const ambiguous = timed.length > 1;
 if (!ambiguous) (timed[0] || next.topics[next.currentTopic]).seconds = target;
 next.seconds = target;
 next.history = next.history.map(h => h.sessionId === next.id ? { ...h, ...(ambiguous ? { timeValid: false } : { seconds: next.topics.find(t => t.id === h.topicId)?.seconds || 0 }) } : h);
 revise(next, '你修正了有效学习耗时，剩余时间已重新计算；修正前后的记录均保留。', [], now);
 return next;
}

export function disputeEvidence(state: Session, evidenceId: string, now = Date.now()): Session {
 const next = copy(state); const evidence = next.profile.evidence.find(e => e.id === evidenceId);
 if (!evidence || evidence.disputed) return state;
 evidence.disputed = true;
 for (const topic of next.topics) if (topic.id === evidence.topicId && (evidence.kind === 'mastery' || evidence.kind === 'misconception') && (topic.evidenceIds.includes(evidenceId) || topic.status === 'needs-verification')) topic.status = 'needs-verification';
 next.history = next.history.map(h => h.evidenceIds.includes(evidenceId) ? { ...h, disputed: true } : h);
 revise(next, '你对一条学习观察提出纠正。该证据保留但已排除，相关掌握结论待重新验证。', [evidenceId], now);
 append(next, 'assistant', '这条判断已标记为有争议，我会保留你的原始回答和判断依据，但不会继续用它证明掌握或校准学习速度。你可以继续聊，也可以重新检查理解。', now);
 return next;
}

const explanations: Record<string, string> = {
 'hash-index': '可以把哈希值和数组下标看成两步：先根据键得到哈希值，再把这个值映射到有限的数组槽位。\n\n它们不是同一个概念。哈希值不同，也可能落到同一个槽位；所以看到相同下标，不能倒推出两个键或哈希值相同。',
 collision: '因为键的可能取值很多，数组槽位却有限。把很多键映射到有限槽位，两个不同的键就可能落到同一个位置，这就是哈希冲突。\n\n“落在同一个位置”和“是同一个键”是两件事。遇到冲突时，HashMap 还需要继续区分键，而不是直接覆盖。',
 'key-equality': '找到数组槽位，只是定位了候选范围。HashMap 还会比较哈希和键的相等性（equals），判断是不是原来那个键。\n\n不同键可以留在同一槽位；put 只有找到相同的键，才更新这个键对应的值。'
};
const checks: Record<string, string[]> = {
 'hash-index': ['现在不看提示，试着解释：哈希值与数组下标有什么区别？两个不同的哈希值，可能对应同一个下标吗？', '换一个场景独立复述：把一组键放进一个容量有限的数组，为什么不能把哈希值直接等同于存储位置？'],
 collision: ['请独立解释：为什么两个不同的键可能落到同一个数组位置？发生这种情况，一定会覆盖旧值吗？', '换一个场景：两个不同的用户 ID 被映射到同一槽位。为什么这有可能发生，为什么还不能判定为同一个键？'],
 'key-equality': ['不看提示说一说：两个键落在同一个槽位，HashMap 怎样决定是保留两个键，还是更新已有的值？', '独立判断：put 一个新键时，定位数组位置之后还需要比较什么？什么时候会更新原值？']
};

// Conservative scripted checks for the built-in example, not a semantic model.
function evaluateAnswer(topicId: string, text: string): 'correct' | 'wrong' | 'unclear' {
 const s = text.replace(/\s/g, '');
 const mistakenIndex = /哈希值(就)?是(数组)?下标|哈希值(和|与)(数组)?下标(是)?(一样|相同|一个东西)/.test(s) && !/不是|不一样|不相同|不等|不能/.test(s);
 const mistakenOverwrite = /(冲突|同一槽位|同一个位置|下标相同).*(一定|直接|总会|就会|就是).*(覆盖|相同键|同一个键)/.test(s) && !/(不一定|不会|不能|并不|不是)/.test(s);
 if (mistakenIndex || mistakenOverwrite) return 'wrong';
 if (topicId === 'hash-index') {
  const distinction = /哈希值/.test(s) && /下标|槽位|位置/.test(s) && /映射|计算|容量|不是|不等|不同/.test(s);
  const collision = /不同/.test(s) && /同一|相同|同个/.test(s) && /可能|可以|会|映射/.test(s);
  return distinction && collision ? 'correct' : 'unclear';
 }
 if (topicId === 'collision') {
  const reason = /有限|容量|槽位少|位置少|取模|映射/.test(s) && /不同|很多|多个/.test(s);
  const noOverwrite = /不一定.*覆盖|不会.*(直接|一定)?覆盖|不能.*覆盖|不代表.*(键相同|相同键|同一个键)|还要.*(比较|equals|判断)/i.test(s);
  return reason && noOverwrite ? 'correct' : 'unclear';
 }
 const compare = /equals|相等性|比较.*键|判断.*键/i.test(s);
 const overwrite = /(相同|同一个|相等).*键.*(更新|覆盖)|(键相同|键相等).*(更新|覆盖)/.test(s);
 return compare && overwrite ? 'correct' : 'unclear';
}

export function sendMessage(state: Session, input: string, now = Date.now()): Session {
 const text = input.trim(); if (!text) return state;
 const next = copy(state);
 // Direct questions select their topic; replies to an ongoing check retain context.
 if (!next.pendingCheck && next.isSample) {
  if (/哈希值.*下标|下标.*哈希值/.test(text)) next.currentTopic = 0;
  else if (/为什么.*冲突|冲突.*为什么/.test(text)) next.currentTopic = 1;
  else if (/equals|怎么.*区分.*键|如何.*区分.*键/i.test(text)) next.currentTopic = 2;
 }
 const user = append(next, 'user', text, now);
 let topic = next.topics[next.currentTopic];
 const source = `${next.title} · ${topic.title}\n${topic.source}`;
 const reply = (content: string, evidenceIds?: string[], cite = true) => { append(next, 'assistant', content, now, cite ? source : undefined, evidenceIds); return next; };
 if (/估时|剩余|多长时间|多久|为什么.*时间/.test(text)) {
  const forecast=next.durationForecast;
  return reply(forecast ? `模型预计总学习时间为 ${forecast.low}–${forecast.high} 分钟。\n\n依据：${forecast.reason}` : '当前没有模型预测，请先说明学习目标。', undefined, false);
 }
 if (next.pendingCheck && /[？?]$|^(为什么|怎么|如何|请问)/.test(text) && !/检查理解/.test(text)) {
  next.pendingCheck.hinted = true;
  return reply(next.isSample ? `先解决你的问题，不急着检查。\n\n${explanations[topic.id]}\n\n本轮已经补充解释，之后回答会先记为提示下理解；你也可以稍后开启新的独立检查。` : `先回看原文：\n\n${topic.source}`);
 }
 if (/^(暂停|休息|先停|停一下)/.test(text)) { next.active = false; return reply('好，先停在这里。计时已暂停，当前对话与理解证据都会保留。回来后可以从这个知识点继续。', undefined, false); }
 if (/跳过|下一[个点]|继续下一|回到上一|上一个/.test(text)) {
  const back = /上一/.test(text);
  if (!back) topic.skipped = topic.status !== 'verified';
  next.currentTopic = Math.max(0, Math.min(next.topics.length - 1, next.currentTopic + (back ? -1 : 1)));
  next.pendingCheck = null; topic = next.topics[next.currentTopic];
  if (topic.status === 'unknown') topic.status = 'learning';
  append(next, 'assistant', `我们${back ? '回到' : '继续聊'}“${topic.title}”。${!back ? '上一点可以稍后再看，跳过不会被记为已掌握。' : ''}\n\n${next.isSample ? explanations[topic.id] : topic.source}`, now, `${next.title} · ${topic.title}\n${topic.source}`); return next;
 }
 if (/^(好的|好|懂了|听懂了|明白了|知道了|嗯|谢谢|ok)[！!。\s]*$/i.test(text)) return reply('好，我们可以继续聊。你说“听懂了”会帮助我调整节奏，但还不足以证明独立掌握；等你愿意时，我们再用一个简短问题确认。', undefined, false);
 if (/检查理解|检查一下|独立复述|考考我|验证理解|再测一次/.test(text)) {
  if (!next.isSample) return reply('你可以用自己的话解释这一段，我会保存你的回答与原文依据。当前自定义资料的语义评估尚未接入模型，所以这次演示不会自动把回答判为已掌握。');
  const variant = topic.status === 'prompted' || topic.hints > 0 ? 1 : 0;
  next.pendingCheck = { topicId: topic.id, hinted: false, variant };
  return reply(checks[topic.id][variant]);
 }
 if (/喜欢|更适合|以后.*(类比|代码|例子)|用.*(类比|代码|例子).*更/.test(text)) {
  const preference = /代码/.test(text) ? '倾向用代码理解概念' : /类比/.test(text) ? '倾向先看生活类比' : '倾向先看具体例子';
  const evidence = observe(next, user, 'preference', `${preference}（用户明确表达；效果待验证）`, 'self-report');
  return reply(`记住了：${preference}。这是你明确表达的偏好，我会在后续对话里参考。它是否真的减少理解耗时，还要结合后续独立回答和实际学习时间观察。`, [evidence.id], false);
 }
 if (/没听懂|不理解|分不清|没明白|混淆/.test(text)) {
  const already = next.profile.evidence.some(e => e.sessionId === next.id && e.topicId === topic.id && e.kind === 'misconception' && !e.disputed);
  const evidence = observe(next, user, 'misconception', `在“${topic.title}”中明确反馈仍有疑问，需要换一种解释；尚不能推断整体理解速度`, 'self-report');
  if (topic.status === 'verified') { topic.status = 'needs-verification'; next.history = next.history.map(h => h.sessionId === next.id && h.topicId === topic.id ? { ...h, passed: false } : h); }
  else topic.status = 'learning';
  topic.hints++; if (next.pendingCheck) next.pendingCheck.hinted = true;
  if (!already) revise(next, `你明确表示“${topic.title}”仍有疑问，先给这一个概念留出补充讲解时间；不会据此判断你的整体能力。`, [evidence.id], now);
  return reply(next.isSample ? `没关系，我们换个角度。\n\n${explanations[topic.id]}\n\n这次只记录这个具体疑问，不把主动提问当作学得慢。` : `我们先拆开原文，只看这一句：\n\n${topic.source.split(/[。\n]/)[0]}。\n\n你可以告诉我具体哪个词或关系不清楚。当前为模拟答疑，我会保留疑问，待接入模型后再给出可靠解释。`, [evidence.id]);
 }
 if (/举.*例|例子|类比|代码|换种|提示|给.*答案|直接解释/.test(text)) {
  topic.hints++; if (topic.status === 'unknown') topic.status = 'learning';
  if (next.pendingCheck) next.pendingCheck.hinted = true;
  if (!next.isSample) return reply(`先回到原文：\n\n${topic.source}\n\n我已记下你需要换一种解释的请求。自定义资料的例子和代码生成需要接入模型，这个演示不会编造补充知识。`);
  const code = /代码/.test(text);
  const content = code ? '【资料外的教学示例】\n```java\n// 两个不同的键可以映射到同一槽位\nmap.put(keyA, "A");\nmap.put(keyB, "B");\n// 只有 keyA 与 keyB 被判定为相同键时才更新原值\n```\n\n定位槽位只是第一步，判断键是否相等是后一步。' : '【资料外的教学类比】\n想象快递柜只有 10 格，却有很多包裹。按编号分配格子时，编号 12 和 22 可能都分到 2 号格。\n\n编号不等于格子号；分到同一格也不等于同一个包裹，还要核对包裹身份。这个类比只帮助区分“映射位置”和“判断身份”，不代表 HashMap 的真实取模算法。';
  return reply(`${content}\n\n${next.pendingCheck ? '这轮已给出提示。接下来的回答会先记为“提示下理解”，之后可以换一道题独立验证。' : '这种解释是否更合适，可以直接告诉我；仅请求例子不会被判断为理解慢。'}`);
 }
 if (next.pendingCheck && next.isSample) {
  const result = evaluateAnswer(topic.id, text);
  if (result === 'correct') {
   const hinted = next.pendingCheck.hinted;
   topic.status = hinted ? 'prompted' : 'verified';
   const evidence = observe(next, user, 'mastery', `${topic.title}：${hinted ? '在提示后完成要点解释，仍需独立验证' : '在本轮无进一步提示的检查中覆盖示例关键要点'}（固定演示规则）`, hinted ? 'observed' : 'verified');
   if (!hinted) completeTopic(next, topic, evidence, now);
   if (!hinted && topic.hints > 0) observe(next, user, 'effectiveness', `${topic.title}：补充讲解后在另一次独立检查中通过；仅为一次观察，不能证明某种教学方式最有效`, 'observed');
   revise(next, hinted ? `“${topic.title}”已达到提示下理解，减少重复讲解，但为独立验证保留时间。` : `“${topic.title}”通过独立复述，移除这部分重复学习安排；其他未检测内容仍保留。`, [evidence.id], now);
   next.pendingCheck = null;
   return reply(hinted ? '这次解释覆盖了示例关键要点。不过刚才有提示，我先记为“提示下理解”，不会直接当成已掌握。之后可以点“检查理解”，换一个场景独立解释。' : `这次你在没有进一步提示的检查中解释了核心关系，我把“${topic.title}”记为“已验证掌握”，。\n\n这是固定示例规则的演示判断，可随时纠正。${topic.seconds > 0 ? '本次有效耗时已保存，下一次同主题预估可参考这条记录。' : '本次还没有有效计时，因此这条记录暂不参与速度校准。'}你可以继续下一点，也可以追问。`, [evidence.id]);
  }
  const wasVerified = topic.status === 'verified';
  topic.status = wasVerified ? 'needs-verification' : 'learning';
  if (wasVerified) next.history = next.history.map(h => h.sessionId === next.id && h.topicId === topic.id ? { ...h, passed: false } : h);
  const evidence = observe(next, user, result === 'wrong' ? 'misconception' : 'mastery', result === 'wrong' ? `${topic.title}：回答混淆了位置、哈希或键身份，需要核对这一概念` : `${topic.title}：本次回答尚不足以覆盖示例检查要点，不能据此判断整体能力`, 'observed');
  if (result === 'wrong' || wasVerified) revise(next, `“${topic.title}”出现需要复核的具体回答，保留补学与复述时间。`, [evidence.id], now);
  next.pendingCheck.hinted = true;
  topic.hints++;
  return reply(`${result === 'wrong' ? '这里有一个关系需要纠正。' : '我还没看到足够完整的要点，先不判为掌握。'}\n\n${explanations[topic.id]}\n\n可以根据这个提示再说一次；提示后的回答会先记为“提示下理解”。`, [evidence.id]);
 }
 // A contradiction can invalidate earlier mastery even outside a formal check.
 if (next.isSample && topic.status === 'verified' && evaluateAnswer(topic.id, text) === 'wrong') {
  topic.status = 'needs-verification';
  const evidence = observe(next, user, 'misconception', `${topic.title}：新回答与先前掌握证据矛盾，重新标为待验证`, 'observed');
  next.history = next.history.map(h => h.sessionId === next.id && h.topicId === topic.id ? { ...h, passed: false } : h);
  revise(next, '新的回答与先前证据矛盾，恢复这部分复核时间。', [evidence.id], now);
  return reply(`你刚才的说法和前面的独立回答有些冲突，我们再核对一下。\n\n${explanations[topic.id]}\n\n先把这一点标为待验证，后面再独立确认。`, [evidence.id]);
 }
 if (/带我学|从头|继续|哈希|HashMap|槽位|下标|键|讲解/i.test(text) && next.isSample) {
  if (topic.status === 'unknown') topic.status = 'learning';
  const preference = [...next.profile.evidence].reverse().find(e => e.kind === 'preference' && !e.disputed);
  const tailored = preference?.text.includes('代码') ? '\n\n按你偏好的代码形式补充一个示例：\n```java\nmap.put(keyA, "A");\nmap.put(keyB, "B"); // 是否更新原值还要判断键是否相等\n```\n【资料外教学示例】' : preference ? '\n\n按你偏好的类比形式：包裹编号与柜子格号是两回事；同一个格号也不意味着是同一件包裹。【资料外教学类比】' : '';
  return reply(`${explanations[topic.id]}${tailored}\n\n你可以接着问，或让我换个例子。等你觉得合适，我们再检查理解。`);
 }
 if (!next.isSample) {
  if (topic.status === 'unknown') topic.status = 'learning';
  return reply(`你的问题已经保存在这段对话里。相关原文是：\n\n${topic.source}\n\n自定义资料的开放式答疑与语义检查需要接入模型。当前我只引用已有资料、记录你的明确反馈，不生成没有依据的掌握结论。`);
 }
 return reply('这个问题超出了当前内置示例能可靠回答的范围。真实版本会由大模型连续答疑；本次演示可以围绕哈希值与下标、哈希冲突、键的相等性继续。\n\n这次提问会保存在对话中，但不会自动扩大学习目标或增加预估时间。', undefined, false);
}
export type ModelReply = { recoveredAnswer?:string|null; durationForecast?:DurationForecast|null; learningFlow?:LearningFlow|null;curriculum?:Curriculum|null;check?:AgentCheck|null;assessment?:Assessment|null;agentRole?:AgentRole|null;runId?:string|null;control?:'pause'|'skip-check'|null;reply: string; learningReference?: string; plan?: TaskPlan|null; provider?:string; github?:Session['github']|null; sources?:{path:string;url:string}[]; asksCheck?:boolean; observation?: { kind: string; text: string; coverage?: number; criticalError?: boolean } | null };
export function applyModelReply(state: Session, text: string, result: ModelReply): Session {
 const next = result.plan && !state.task && !state.source && state.topics.every(t=>t.base===0) ? initializeTask(state, result.plan) : structuredClone(state);
 if(state.learningFlow&&result.plan&&!state.task){next.topics=structuredClone(state.topics);next.currentTopic=state.currentTopic;next.pendingCheck=structuredClone(state.pendingCheck);}
 if(result.durationForecast)next.durationForecast=structuredClone(result.durationForecast);
 if(result.durationForecast&&result.plan&&!state.task)next.estimateVersions[next.estimateVersions.length-1].reason=result.durationForecast.reason;
 const now = Date.now();
 const user = append(next, 'user', text, now);
 const topic = next.topics[next.currentTopic];
 const ids: string[] = [];
 const fabricatedPractice=!!next.practice && (/(?:^|\n)\s*\d+[.、．)]\s*\d+\s*[×÷+−*/-]\s*\d+\s*=\s*[?？]/.test(result.reply)||/作废|本组\s*\d+\/\d+\s*正确|累计首次作答/.test(result.reply));
 if(fabricatedPractice)result={...result,reply:'当前题组和评分由程序保存，讲解不会作废或替换它们。'+(next.practice!.pending.length?'\n\n'+next.practice!.pending.map((q,i)=>`${i+1}. ${q.expression} = ?`).join('\n'):'请说“继续”生成下一组题目。'),observation:null,asksCheck:false};
 const o = result.observation?.kind==='mastery'&&result.agentRole ? null : result.observation;
 if (o && ['preference','misconception','mastery','foundation'].includes(o.kind) && typeof o.text === 'string' && o.text.length < 600) {
  const validMastery = o.kind !== 'mastery' || (!next.practice && (!!next.source || !!next.github || !!result.github) && !!next.pendingCheck && !next.pendingCheck.hinted && !/提示|告诉我答案|不会/.test(text) && o.coverage !== undefined && o.coverage >= .8 && o.coverage <= 1 && o.criticalError === false);
  if (validMastery) {
   const e = observe(next, user, o.kind as Evidence['kind'], o.text, o.kind === 'mastery' ? 'verified' : ['foundation','preference'].includes(o.kind) ? 'self-report' : 'observed'); ids.push(e.id);
   if (o.kind === 'mastery') {
    if (next.github || result.github) { topic.status = 'learning'; revise(next, '已记录本次独立回答，后续继续学习和验证。', ids, now); }
    else { topic.status = 'verified'; completeTopic(next, topic, e, now); revise(next, '独立检查得到掌握证据，移除已验证内容的重复学习安排。', ids, now); }
   }
   if (o.kind === 'misconception') { topic.status = 'learning'; if(!next.practice) revise(next, '本轮对话暴露具体理解疑问，保留补充解释时间。', ids, now); }
  }
 }
 const flow=result.learningFlow;
 const acceptsFlow=validFlow(flow,next.learningFlow);
 const assessment=result.assessment;
 const validAssessment=assessment && (result.agentRole==='assessor'||(acceptsFlow&&flow.lastAssessment?.checkId===assessment.checkId)) && !next.practice && !!next.pendingCheck?.id && assessment.checkId===next.pendingCheck.id && assessment.topicId===topic.id;
 if((flow&&!acceptsFlow)||(assessment&&!validAssessment)){append(next,'assistant','这份学习结果已过时，没有更新进度或当前题目。请刷新后继续。',now);return next;}
 if(validAssessment){
  const recoveredUser = result.recoveredAnswer ? append(next, 'user', result.recoveredAnswer, now) : null;
  const passed=assessment.status==='passed'&&assessment.coverage>=.8&&!assessment.criticalError&&!next.pendingCheck?.hinted;
  const e=observe(next,recoveredUser || user,passed?'mastery':assessment.status==='prompted'?'mastery':'misconception',`本次检查：${next.pendingCheck?.question || topic.title}；${assessment.feedback}`,passed?'verified':'observed');
  ids.push(e.id);
  // A passed check covers its rubric, never the entire lesson or speed sample.
  topic.status=assessment.status==='prompted'?'prompted':'learning';
 }
 if(acceptsFlow&&(!assessment||validAssessment))applyLearningFlow(next,flow);
 else if (next.pendingCheck) next.pendingCheck = null;
 if (!result.agentRole && /检查理解|独立复述|考考我/.test(text)) next.pendingCheck = { topicId: topic.id, hinted: false, variant: 0 };
 if (result.asksCheck && !next.practice && (!result.agentRole || result.check)) next.pendingCheck = { topicId: topic.id, hinted: false, variant: 0 };
 if(result.check&&!next.practice&&result.check.topicId===next.topics[next.currentTopic].id)next.pendingCheck={...result.check,variant:0};
 if(result.curriculum&&!next.learningFlow)next.curriculum=structuredClone(result.curriculum);
 if(result.control==='pause')Object.assign(next,setActive(next,false,now));
 if(acceptsFlow&&(state.learningFlow?.phase==='paused'||/^(继续|接着|恢复|我回来了)/.test(text.trim()))&&flow.phase!=='paused'&&flow.phase!=='completed')Object.assign(next,setActive(next,true,now));
 if(acceptsFlow&&flow.phase==='completed'&&state.learningFlow?.phase!=='completed'&&flow.steps.every(s=>s.status==='passed')){
  next.estimateVersions.push({id:uid(),at:now,usedSeconds:next.seconds,remaining:{low:0,high:0},reason:'本计划各步骤的完成标准均已独立验证，当前计划没有待学步骤。本次记录不会自动作为速度校准样本。',evidenceIds:ids});
 }
 if (result.github) next.github = result.github;
 const intro = next.task && !state.task ? (result.learningReference && next.task.kind === 'learning'
  ? `已参考之前的学习对话：${result.learningReference}。\n\n**本次模型初估：${next.task.initialLow}–${next.task.initialHigh} 分钟。** 已有学习经历可参考，本次掌握情况仍需独立检查。`
  : introduction(next.task, next.profile.evidence.some(e=>e.kind==='foundation'&&!e.disputed&&e.sessionId===next.id))) : '';
 const message = append(next, 'assistant', intro ? (next.task?.kind === 'learning' || result.github || result.sources?.length ? `${intro}\n\n${result.reply}` : intro) : result.reply, now, undefined, ids);
 message.provider = result.provider || 'DeepSeek';
 message.sources = result.sources;
 message.agentRole=result.agentRole;message.runId=result.runId;
 if(validAssessment)message.assessment=assessment;
 return next;
}
