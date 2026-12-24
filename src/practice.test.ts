import {describe,it,expect} from 'vitest';
import {applyModelReply,createSession,correctTime,addStudySeconds,setActive,setStudyMode} from './conversation';
import {initializeTask,handlePracticeMessage,repairPracticeMismatch,type TaskPlan} from './practice';
const plan:TaskPlan={title:'100道20以内口算',goal:'完成100题并订正错题',kind:'arithmetic',totalUnits:100,maxNumber:20,initialLow:8,initialHigh:15};
const start=()=>applyModelReply(setActive(createSession({source:''}),true),'想做100道20以内口算',{reply:'模型回复',plan});
function answer(s:ReturnType<typeof start>,wrong=false){return s.practice!.pending.map(q=>q.answer+(wrong?1:0)).join(',');}
describe('task estimate before optional diagnosis',()=>{
 it('retains a completed exercise even when every group lacked timing',()=>{
  let s=initializeTask(createSession({source:''}),{...plan,totalUnits:5});
  s=handlePracticeMessage(s,'直接开始')!;s=handlePracticeMessage(s,answer(s))!;
  expect(s.history).toHaveLength(1);expect(s.history[0].seconds).toBe(0);
  expect(s.history[0].timeValid).toBe(false);expect(s.history[0].totalAttempts).toBe(5);
 });
 it('records actual duration without replacing the model estimate',()=>{
  let s=initializeTask(setActive(createSession({source:''}),true),{...plan,initialLow:120,initialHigh:150});
  s=handlePracticeMessage(s,'先摸底')!;s=addStudySeconds(s,10);s=handlePracticeMessage(s,answer(s))!;
  expect(s.baseline).toEqual({low:120,high:150});
  expect(s.estimateVersions.at(-1)!.remaining.high).toBe(150);
  expect(s.practice!.measuredSeconds).toBe(10);
  expect(s.messages.at(-1)!.text).not.toContain('预计还需');
  expect(s.messages.at(-1)!.text).not.toMatch(/最初|原始预测|仍保留/);
  expect(s.estimateVersions[0].remaining).toEqual({low:120,high:150});
 });
 it('saves model baseline immediately without waiting for a diagnostic',()=>{const s=start();expect(s.baseline).toEqual({low:8,high:15});expect(s.practice!.completed).toBe(0);expect(s.messages.at(-1)!.text).toContain('8–15');expect(s.messages.at(-1)!.text).toContain('直接开始');});
 it('ignores replacement estimates once the task is set',()=>{const s=start();expect(applyModelReply(s,'继续',{reply:'继续',plan:{...plan,initialLow:1,initialHigh:2}}).baseline).toEqual(s.baseline);});
 it('supports direct start and includes diagnostic items in the target',()=>{for(const intent of ['先摸底','直接开始']){let s=handlePracticeMessage(start(),intent)!;expect(s.practice!.pending).toHaveLength(5);expect(s.active).toBe(true);for(const q of s.practice!.pending){expect(q.answer).toBeGreaterThanOrEqual(0);expect(q.answer).toBeLessThanOrEqual(20);}s=addStudySeconds(s,10);s=handlePracticeMessage(s,answer(s))!;expect(s.practice!.completed).toBe(5);expect(s.practice!.correct).toBe(5);expect(s.baseline).toEqual({low:8,high:15});expect(s.estimateVersions).toHaveLength(1);}});
 it('uses actual timed performance rather than an age label',()=>{const initial=handlePracticeMessage(start(),'直接开始')!;const fast=handlePracticeMessage(addStudySeconds(initial,10),answer(initial))!;const slow=handlePracticeMessage(addStudySeconds(initial,60),answer(initial))!;expect(fast.practice!.measuredSeconds).toBe(10);expect(slow.practice!.measuredSeconds).toBe(60);expect(fast.estimateVersions).toEqual(slow.estimateVersions);});
 it('keeps failed items for correction and only saves a completed sample once',()=>{let s=initializeTask(setActive(createSession({source:''}),true),{...plan,totalUnits:5});s=handlePracticeMessage(s,'先摸底')!;s=addStudySeconds(s,10);s=handlePracticeMessage(s,answer(s,true))!;expect(s.practice!.mistakes).toHaveLength(5);expect(s.history).toHaveLength(0);s=handlePracticeMessage(s,'继续')!;expect(s.practice!.pending.every(q=>q.correction)).toBe(true);s=addStudySeconds(s,20);s=handlePracticeMessage(s,answer(s))!;expect(s.practice!.completed).toBe(5);expect(s.practice!.correct).toBe(5);expect(s.practice!.firstCorrect).toBe(0);expect(s.history).toHaveLength(1);expect(s.history[0].seconds).toBe(30);expect(handlePracticeMessage(s,'继续')!.history).toHaveLength(1);});
 it('does not calibrate with zero time or change progress on malformed submissions',()=>{const s=handlePracticeMessage(start(),'直接开始')!;const bad=handlePracticeMessage(s,'1 2')!;expect(bad.practice!.completed).toBe(0);const good=handlePracticeMessage(s,answer(s))!;expect(good.estimateVersions).toHaveLength(1);expect(good.history).toHaveLength(0);});
 it('does not reuse uncertain group durations after a total-time correction',()=>{let s=handlePracticeMessage(start(),'直接开始')!;s=addStudySeconds(s,10);s=handlePracticeMessage(s,answer(s))!;expect(s.practice!.records).toHaveLength(1);s=correctTime(s,120);expect(s.practice!.records).toHaveLength(0);expect(s.practice!.timingAdjusted).toBe(true);expect(s.baseline).toEqual({low:8,high:15});});
 it('retains pending questions on pause and ignores non-practice sessions',()=>{const s=handlePracticeMessage(start(),'直接开始')!;const paused=handlePracticeMessage(s,'暂停')!;expect(paused.active).toBe(false);expect(paused.practice!.pending).toEqual(s.practice!.pending);expect(addStudySeconds(paused,60).seconds).toBe(0);expect(handlePracticeMessage(setActive(createSession({source:''}),true),'直接开始')).toBeNull();});
 it('keeps the timer running between groups but respects a manual pause',()=>{
  let s=handlePracticeMessage(start(),'直接开始')!;
  s=addStudySeconds(s,10);s=handlePracticeMessage(s,answer(s))!;
  expect(s.active).toBe(true);
  s=setActive(s,false);s=handlePracticeMessage(s,'继续')!;
  expect(s.active).toBe(false);
 });
 it('saves the displayed whole-task learning time, including between-group conversation',()=>{
  let s=initializeTask(setActive(createSession({source:''}),true),{...plan,totalUnits:10});
  s=handlePracticeMessage(s,'直接开始')!;s=addStudySeconds(s,10);s=handlePracticeMessage(s,answer(s))!;
  s=addStudySeconds(s,30);s=handlePracticeMessage(s,'继续')!;
  s=addStudySeconds(s,10);s=handlePracticeMessage(s,answer(s))!;
  expect(s.seconds).toBe(50);expect(s.practice!.measuredSeconds).toBe(20);
  expect(s.history[0].seconds).toBe(50);expect(s.active).toBe(false);
 });
 it('counts foreground model waiting but not background in completed arithmetic time',()=>{
  let s=initializeTask(setActive(createSession({source:''}),true),{...plan,totalUnits:5});
  s=handlePracticeMessage(s,'直接开始')!;
  s=addStudySeconds(s,10);
  s=setStudyMode(s,{waiting:true},s.timerUpdatedAt);
  s=addStudySeconds(s,20);
  s=setStudyMode(s,{hidden:true},s.timerUpdatedAt);
  s=addStudySeconds(s,30);
  s=setStudyMode(s,{waiting:false,hidden:false},s.timerUpdatedAt);
  s=handlePracticeMessage(s,answer(s))!;
  expect(s.seconds).toBe(60);expect(s.studyTiming?.effectiveSeconds).toBe(30);
  expect(s.practice?.measuredSeconds).toBe(30);expect(s.history[0].seconds).toBe(30);
  expect(s.history[0].timeValid).toBe(true);expect(s.active).toBe(false);
 });
});


it('generates and grades the requested multiplication or division operation',()=>{
 for(const operations of ['multiply-divide','multiply','divide'] as const){
  let s=initializeTask(setActive(createSession({source:''}),true),{...plan,totalUnits:5,operations});
  s=handlePracticeMessage(s,'直接开始')!;
  for(const q of s.practice!.pending){
   expect(q.expression).toMatch(operations==='multiply'?/×/:operations==='divide'?/÷/:/×|÷/);
   const [a,operator,b]=q.expression.split(' ');expect(Number(a)).toBeLessThanOrEqual(20);expect(Number(b)).toBeGreaterThan(0);
   expect(q.answer).toBe(operator==='×'?Number(a)*Number(b):Number(a)/Number(b));
   expect(Number.isInteger(q.answer)).toBe(true);expect(q.answer).toBeLessThanOrEqual(20);
  }
  s=addStudySeconds(s,10);s=handlePracticeMessage(s,answer(s))!;
  expect(s.practice!.correct).toBe(5);expect(s.history[0].signature).toContain(operations);
 }
});


it('does not claim an existing addition task switched when a different operation is requested',()=>{
 const s=handlePracticeMessage(start(),'直接开始')!;
 const next=handlePracticeMessage(s,'我想换成乘除法')!;
 expect(next.practice).toEqual(s.practice);
 expect(next.messages.at(-1)?.text).toContain('新对话');
});


it('invalidates a legacy mismatched group without retaining its wrong grades or speed',()=>{
 let s=initializeTask(createSession({source:''}),{...plan,title:'100以内乘除法',goal:'完成乘除法',operations:'multiply-divide'});
 s.messages.push({id:'wrong',role:'assistant',text:'开始这一组\n1. 57 − 39 = ?',topicId:s.topics[0].id,at:1});
 s.practice!.completed=5;s.practice!.mistakes=[{id:'q',expression:'57 − 39',answer:18,correction:false}];
 s.practice!.records=[{messageId:'answer',count:5,correct:0,seconds:18}];
 const repaired=repairPracticeMismatch(s);
 expect(repaired.practice!.completed).toBe(0);expect(repaired.practice!.mistakes).toEqual([]);expect(repaired.practice!.records).toEqual([]);
 expect(repaired.practiceRepairs![0].previous.completed).toBe(5);
 expect(repairPracticeMismatch(repaired)).toBe(repaired);
 const next=handlePracticeMessage(repaired,'直接开始')!;expect(next.practice!.pending.every(q=>/[×÷]/.test(q.expression))).toBe(true);
});

it('does not let a model replace stored questions or grade an unissued group',()=>{
 const s=handlePracticeMessage(start(),'直接开始')!;
 const result=applyModelReply(s,'不是乘除法吗',{reply:'作废旧题。\n1. 18 × 3 = ?',observation:{kind:'misconception',text:'不应该记录为学习误区'}});
 expect(result.practice).toEqual(s.practice);expect(result.messages.at(-1)?.text).not.toContain('18 × 3');expect(result.profile).toEqual(s.profile);
 const empty=initializeTask(createSession({source:''}),plan);
 expect(handlePracticeMessage(empty,'54，8，195，62，46')!.messages.at(-1)?.text).toContain('不会被判分');
});
