import { describe, expect, it } from 'vitest';
import { addStudySeconds, applyModelReply, correctTime, createSession, disputeEvidence, sendMessage, setActive, startOnFirstQuestion, syncTimer, type Completion, type Session } from './conversation';

const explanation = '哈希值不是数组下标，下标由哈希值映射到有限的容量中，不同哈希值可能映射到同一个下标。';
const session = () => createSession({ now: 1000 });
function answerCheck(s: Session, hinted = false) {
 let n = sendMessage(s, '检查理解', 2000);
 if (hinted) n = sendMessage(n, '给个提示', 3000);
 return sendMessage(n, explanation, 4000);
}
const historical: Completion = { id: 'old', sessionId: 'previous', topicId: 'hash-index', title: '哈希值与数组下标', seconds: 300, baseline: { low: 6, high: 10 }, personalized: { low: 6, high: 10 }, at: 500, passed: true, disputed: false, evidenceIds: ['previous-evidence'] };

describe('conversation-first learning evidence', () => {
 it('starts on the first question, counts waiting, and never overrides a manual pause',()=>{
  let s=startOnFirstQuestion(createSession({source:''}),1000);
  expect(s.active).toBe(true);
  s=syncTimer(s,11000);expect(s.seconds).toBe(10);
  s=applyModelReply(s,'我想学口算',{reply:'开始',plan:{title:'口算',goal:'练习',kind:'arithmetic',totalUnits:5,maxNumber:20,initialLow:1,initialHigh:2}});
  expect(s.seconds).toBe(10);expect(s.active).toBe(true);
  s=setActive(s,false,16000);expect(s.seconds).toBe(15);
  expect(startOnFirstQuestion(s,50000).active).toBe(false);
  expect(syncTimer(s,50000).seconds).toBe(15);
 });
 it('keeps GitHub sources and teaching with the initial estimate, and tracks independent checks',()=>{
  const s=createSession({source:''});
  const github={repo:'user/repo',files:[{repo:'user/repo',path:'README.md',url:'https://github.com/user/repo/blob/main/README.md',content:'内容',truncated:false}]};
  const first=applyModelReply(s,'学习这个 GitHub 项目',{reply:'先看项目介绍。你能复述核心功能吗？',github,sources:[{path:'README.md',url:github.files[0].url}],asksCheck:true,plan:{title:'学习项目',goal:'理解架构',kind:'learning',initialLow:10,initialHigh:20}});
  expect(first.messages.at(-1)?.text).toContain('本次');
  expect(first.messages.at(-1)?.text).toContain('先看项目介绍');
  expect(first.messages.at(-1)?.sources?.[0].path).toBe('README.md');
  expect(first.github?.repo).toBe('user/repo');expect(first.pendingCheck).not.toBeNull();
  const observation={kind:'mastery' as const,text:'理解核心功能',coverage:1,criticalError:false};
  expect(applyModelReply(first,'请给我提示',{reply:'好的',observation}).topics[0].status).not.toBe('verified');
  const checked=applyModelReply(first,'项目的核心功能是学习',{reply:'正确',observation});
  expect(checked.profile.evidence.at(-1)?.strength).toBe('verified');
  expect(checked.topics[0].status).toBe('learning');expect(checked.history).toHaveLength(0);
 });
 it('keeps starting foundation as self-report rather than verified mastery',()=>{
  const s=createSession({source:''});
  expect(s.messages[0].text).toContain('目前的基础');
  const next=applyModelReply(s,'我很熟练，只想练速度',{reply:'可以直接开始',observation:{kind:'foundation',text:'用户自述口算熟练，待摸底验证'}});
  expect(next.profile.evidence.at(-1)?.kind).toBe('foundation');
  expect(next.profile.evidence.at(-1)?.strength).toBe('self-report');
  expect(next.history).toHaveLength(0);
 });
 it('creates a free conversation without importing sample material or inventing estimates', () => {
  const previous = sendMessage(session(), '我喜欢代码');
  const free = createSession({ source:'', history:previous.history, priorProfile:previous.profile });
  expect(free.source).toBe(''); expect(free.isSample).toBe(false);
  expect(free.messages[0].text).not.toContain('HashMap');
  expect(free.profile).toEqual(previous.profile);
  expect(free.personalized).toEqual({low:0,high:0});
  const response = applyModelReply(free, '想练口算', {reply:'可以直接开始，先聊聊难度。'});
  expect(response.messages.at(-1)?.text).toContain('直接开始');
  expect(response.history).toHaveLength(0);
 });
 it('accepts model teaching but prevents unrequested mastery assertions', () => {
  const result = { reply: '继续学习', observation: {kind:'mastery',text:'已经理解',coverage:1,criticalError:false} };
  expect(applyModelReply(session(), '好的', result).topics[0].status).not.toBe('verified');
  const checked = sendMessage(session(), '检查理解');
  expect(applyModelReply(checked, explanation, result).topics[0].status).toBe('verified');
  const hinted = sendMessage(checked, '给个提示');
  expect(applyModelReply(hinted, explanation, result).topics[0].status).not.toBe('verified');
 });
 it('starts a conversation with wider estimate, without invented learner evidence', () => {
  const s = session(); expect(s.messages[0].role).toBe('assistant'); expect(s.profile.evidence).toEqual([]);
  expect(s.topics).toHaveLength(3); expect(s.estimateVersions).toHaveLength(1); expect(s.active).toBe(false);
 });
 it('does not infer mastery or slowness from acknowledgments and repeated questions', () => {
  let s = sendMessage(session(), '带我学', 1100);
  for (let i = 0; i < 5; i++) s = sendMessage(s, '为什么会发生哈希冲突？', 1200 + i);
  s = sendMessage(s, '听懂了', 1300);
  expect(s.topics.some(t => t.status === 'verified')).toBe(false); expect(s.profile.evidence).toEqual([]);
  expect(s.estimateVersions).toHaveLength(1); expect(s.history).toHaveLength(0);
 });
 it('keeps hinted success separate from a later independent check', () => {
  const hinted = answerCheck(session(), true);
  expect(hinted.topics[0].status).toBe('prompted'); expect(hinted.history).toHaveLength(0);
  const independent = answerCheck(hinted);
  expect(independent.topics[0].status).toBe('verified'); expect(independent.history).toHaveLength(1);
  expect(independent.profile.evidence.some(e => e.kind === 'effectiveness')).toBe(true);
  expect(independent.baseline).toEqual(hinted.baseline);
  expect(independent.estimateVersions).toEqual(hinted.estimateVersions);
 });
 it('ties explicit teaching preferences to messages without claiming effectiveness', () => {
  const s = sendMessage(session(), '我更喜欢先看代码', 1100);
  const e = s.profile.evidence[0]; expect(e.kind).toBe('preference'); expect(e.strength).toBe('self-report');
  expect(s.messages.find(m => m.id === e.messageId)?.text).toBe('我更喜欢先看代码');
  expect(s.profile.evidence.some(e => e.kind === 'effectiveness')).toBe(false); expect(s.estimateVersions).toHaveLength(1);
 });
 it('adds a specific uncertainty once, rather than labeling global ability', () => {
  const s = sendMessage(session(), '我分不清哈希值和数组下标', 1200);
  const again = sendMessage(s, '还没听懂', 1300);
  expect(s.profile.evidence[0].kind).toBe('misconception');
  expect(s.estimateVersions).toHaveLength(1); expect(again.estimateVersions).toHaveLength(1);
  expect(s.profile.evidence[0].text).not.toContain('理解能力差');
 });
 it('preserves progress context while skip never means mastery', () => {
  const s = sendMessage(session(), '跳过', 1100);
  expect(s.currentTopic).toBe(1); expect(s.topics[0].skipped).toBe(true); expect(s.topics[0].status).toBe('unknown');
  const back = sendMessage(s, '回到上一点', 1200); expect(back.currentTopic).toBe(0); expect(back.history).toHaveLength(0);
 });
 it('invalidates earlier mastery when a later answer contradicts it', () => {
  const good = answerCheck(session());
  const changed = sendMessage(good, '哈希值就是数组下标', 5000);
  expect(changed.topics[0].status).toBe('needs-verification'); expect(changed.history[0].passed).toBe(false);
 });
 it('retains disputed evidence but excludes its completed record', () => {
  const s = answerCheck(addStudySeconds(setActive(session(), true), 45));
  const evidence = s.profile.evidence.find(e => e.strength === 'verified')!;
  const disputed = disputeEvidence(s, evidence.id, 5000);
  expect(disputed.profile.evidence.find(e => e.id === evidence.id)?.disputed).toBe(true);
  expect(disputed.history[0].disputed).toBe(true); expect(disputed.topics[0].status).toBe('needs-verification');
  const next = createSession({ history: disputed.history, now: 6000 }); expect(next.calibrationIds).toEqual([]);
  expect(disputeEvidence(disputed, evidence.id, 7000)).toBe(disputed);
 });
 it('retains prior profile references across conversations, while rechecking mastery', () => {
  let s = sendMessage(session(), '我喜欢生活类比', 1100); s = answerCheck(s);
  const next = createSession({ history: s.history, priorProfile: s.profile, now: 6000 });
  expect(next.profile).toEqual(s.profile); expect(next.profile.evidence[0].sessionId).toBe(s.id);
  expect(next.topics[0].status).toBe('needs-verification'); expect(next.calibrationIds).toEqual([]);
 });
});

describe('qualified timing and calibration', () => {
 it('does not grade a time question or a clarification as an answer', () => {
  let s = sendMessage(session(), '检查理解');
  s = sendMessage(s, '还需要多久？');
  expect(s.profile.evidence).toEqual([]);
  s = sendMessage(s, '为什么不同的哈希值能落到同一个槽位？');
  expect(s.profile.evidence).toEqual([]);
  expect(s.pendingCheck?.hinted).toBe(true);
 });
 it('uses remembered preferences in later teaching', () => {
  const s = sendMessage(sendMessage(session(), '我喜欢先看代码'), '带我学');
  expect(s.messages.at(-1)?.text).toContain('```java');
 });
 it('excludes ambiguous corrected task times from future calibration', () => {
  let s = answerCheck(addStudySeconds(setActive(session(), true), 30));
  s = sendMessage(s, '跳过');
  s = addStudySeconds(setActive(s, true), 30);
  s = correctTime(s, 600);
  expect(s.history[0].timeValid).toBe(false);
  expect(createSession({ history: s.history }).calibrationIds).toEqual([]);
 });
 it('counts only explicit active time and excludes answer wait by default', () => {
  const s = session(); expect(addStudySeconds(s, 20)).toBe(s);
  let n = addStudySeconds(setActive(s, true, 1000), 20); expect(n.seconds).toBe(20); expect(n.topics[0].seconds).toBe(20);
  n = setActive(n, false, 1000); expect(addStudySeconds(n, 30)).toBe(n);
  expect(sendMessage(n, '好的', 999999).seconds).toBe(20);
 });
 it('keeps corrections and synchronizes saved sample timing', () => {
  const s = answerCheck(addStudySeconds(setActive(session(), true), 30));
  const n = correctTime(s, 600, 5000);
  expect(n.seconds).toBe(600); expect(n.history[0].seconds).toBe(600);
  expect(n.corrections).toEqual([{ at: 5000, before: 30, after: 600 }]);
  expect(n.baseline).toEqual(s.baseline); expect(correctTime(n, -1)).toBe(n);
 });
 it('calibrates only related, completed, undisputed and past timed samples', () => {
  const history: Completion[] = [historical, { ...historical, id: 'future', at: 2000 }, { ...historical, id: 'disputed', disputed: true }, { ...historical, id: 'unfinished', passed: false }, { ...historical, id: 'zero', seconds: 0 }, { ...historical, id: 'unrelated', topicId: 'other' }];
  const s = createSession({ history, now: 1000 }); expect(s.calibrationIds).toEqual([]); expect(s.history).toHaveLength(history.length);
  expect(s.baseline).toEqual(session().baseline); expect(s.personalized.high).toBeLessThanOrEqual(s.baseline.high);
 });
 it('never mutates caller state and de-duplicates topic completion records', () => {
  const s = session(); const before = JSON.stringify(s); const next = answerCheck(answerCheck(s));
  expect(JSON.stringify(s)).toBe(before); expect(next.history).toHaveLength(1);
 });
});

describe('custom materials', () => {
 it('quotes custom source without importing HashMap facts or fabricated mastery', () => {
  const s = createSession({ source: '# 光合作用\n植物通过光合作用将光能转化为化学能。', title: '植物学习', now: 1000 });
  const n = sendMessage(s, '举个例子', 1100);
  expect(n.messages.at(-1)!.text).toContain('植物通过光合作用');
  expect(n.messages.at(-1)!.text).not.toContain('HashMap');
  const check = sendMessage(n, '检查理解', 1200); const answer = sendMessage(check, '植物通过光合作用将光能转化为化学能', 1300);
  expect(answer.topics[0].status).not.toBe('verified'); expect(answer.history).toHaveLength(0);
 });
 it('accepts plain text without headings', () => { expect(createSession({ source: '这是一份没有标题的资料，也可以在对话中查看。' }).topics).toHaveLength(1); });
});
