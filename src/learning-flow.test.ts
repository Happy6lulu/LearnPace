import {describe,it,expect} from 'vitest';
import {applyModelReply,createSession,type Assessment} from './conversation';
import {type LearningFlow} from './learning-flow';
import {restorePausedNotebook} from './storage';
import {exportNotebook,importNotebook} from './backup';

const grade:Assessment={checkId:'check-a',topicId:'lesson-a',status:'passed',coverage:1,criticalError:false,basis:'model-generated',feedback:'覆盖全部完成标准',items:[{index:0,met:true,quote:'比较',reason:'原话依据'}]};
function flow():LearningFlow{
 const steps=[{id:'lesson-a',title:'条件',goal:'解释比较',prerequisites:['变量'],criteria:['解释比较'],status:'active' as const,attempts:0},
  {id:'lesson-b',title:'循环',goal:'解释循环',prerequisites:[],criteria:['解释循环'],status:'pending' as const,attempts:0}];
 return {version:1,revision:1,phase:'awaiting-answer',sourceHash:'source',steps,current:0,curriculum:{goal:'Python',steps},
  pendingCheck:{id:'check-a',topicId:'lesson-a',question:'独立说明比较',hinted:false},lastAssessment:null,lastReply:'讲解条件',taskPlan:null,returnTo:null,replans:0,lastRequest:'request'};
}
function started(){const value=flow();return applyModelReply(createSession({source:''}),'学Python',{reply:'第一步',agentRole:'teacher',learningFlow:value,check:value.pendingCheck,asksCheck:true});}

describe('durable learning loop',()=>{
 it('applies the first planned lesson and check to the same new topic',()=>{
  const session=started();expect(session.topics[session.currentTopic].id).toBe('lesson-a');expect(session.pendingCheck?.id).toBe('check-a');
  expect(session.learningFlow?.phase).toBe('awaiting-answer');expect(session.history).toHaveLength(0);
 });
 it('records the assessed answer on its original topic before accepting next-lesson teaching',()=>{
  const initial=started();initial.topics[initial.currentTopic].seconds=30;
  const nextFlow=flow();nextFlow.revision=4;nextFlow.current=1;nextFlow.steps[0].status='passed';nextFlow.steps[1].status='active';nextFlow.lastAssessment=grade;
  nextFlow.pendingCheck={id:'check-b',topicId:'lesson-b',question:'说明循环',hinted:false};
  const next=applyModelReply(initial,'比较',{reply:'通过，开始循环',agentRole:'teacher',assessment:grade,learningFlow:nextFlow,check:nextFlow.pendingCheck,asksCheck:true});
  expect(next.topics[next.currentTopic].id).toBe('lesson-b');expect(next.pendingCheck?.id).toBe('check-b');
  expect(next.profile.evidence.at(-1)?.topicId).toBe('lesson-a');expect(next.topics.find(t=>t.id==='lesson-a')?.status).toBe('verified');
  expect(next.topics.find(t=>t.id==='lesson-a')?.seconds).toBe(30);expect(next.history).toHaveLength(0);
  expect(next.messages.at(-1)?.assessment?.checkId).toBe('check-a');
 });
 it('keeps the original topic active while remedial teaching replaces a failed check',()=>{
  const initial=started();const value=flow();value.revision=3;value.lastAssessment={...grade,status:'needs-review',coverage:0};value.pendingCheck={...value.pendingCheck!,id:'check-new'};
  const next=applyModelReply(initial,'不知道比较含义',{reply:'针对性补学',agentRole:'teacher',assessment:value.lastAssessment,learningFlow:value,check:value.pendingCheck,asksCheck:true});
  expect(next.currentTopic).toBe(initial.currentTopic);expect(next.pendingCheck?.id).toBe('check-new');expect(next.topics[next.currentTopic].status).toBe('learning');
  expect(next.profile.evidence.at(-1)?.kind).toBe('misconception');
 });
 it('preserves pending questions while paused and after database-style restoration',()=>{
  const initial=started();const value=flow();value.revision=2;value.phase='paused';value.resumePhase='awaiting-answer';
  const paused=applyModelReply({...initial,active:true},'累了',{reply:'已暂停',agentRole:'teacher',control:'pause',learningFlow:value});
  expect(paused.active).toBe(false);expect(paused.pendingCheck?.id).toBe('check-a');
  const restored=restorePausedNotebook(JSON.stringify({version:2,current:paused,archive:[]}))!.current;
  expect(restored.learningFlow?.phase).toBe('paused');expect(restored.pendingCheck?.id).toBe('check-a');expect(restored.active).toBe(false);
  const resumedFlow=flow();resumedFlow.revision=3;
  const resumed=applyModelReply(restored,'继续',{reply:'接着上次题目',agentRole:'teacher',learningFlow:resumedFlow,check:resumedFlow.pendingCheck});
  expect(resumed.active).toBe(true);expect(resumed.pendingCheck?.id).toBe('check-a');
  const cold=restorePausedNotebook(JSON.stringify({version:2,current:initial,archive:[]}))!.current;
  expect(cold.active).toBe(false);
  expect(applyModelReply(cold,'继续',{reply:'恢复题目',agentRole:'teacher',learningFlow:resumedFlow,check:resumedFlow.pendingCheck}).active).toBe(true);
 });
 it('rejects outdated workflow responses without clearing the current check',()=>{
  const initial=started();initial.learningFlow!.revision=5;
  const next=applyModelReply(initial,'比较',{reply:'过时结果',agentRole:'teacher',learningFlow:flow(),assessment:{...grade,checkId:'old'}});
  expect(next.pendingCheck?.id).toBe('check-a');expect(next.learningFlow?.revision).toBe(5);expect(next.profile.evidence).toHaveLength(0);
 });
 it('portable copies do not retain server execution or question bindings',()=>{
  const initial=started();const imported=importNotebook(exportNotebook({version:2,current:initial,archive:[]}),{version:2,current:createSession({source:''}),archive:[]});
  expect(imported.notebook.archive[0].learningFlow).toBeUndefined();expect(imported.notebook.archive[0].pendingCheck).toBeNull();
  expect(initial.learningFlow).toBeDefined();
 });
 it('finishes only the declared plan and preserves the initial forecast without creating speed samples',()=>{
  const initial=started();initial.baseline={low:10,high:20};initial.personalized={low:10,high:20};
  const value=flow();value.revision=5;value.phase='completed';value.steps.forEach(s=>s.status='passed');value.pendingCheck=null;value.lastAssessment=grade;
  const result=applyModelReply(initial,'比较',{reply:'本计划完成',agentRole:'assessor',assessment:grade,learningFlow:value});
  expect(result.estimateVersions.at(-1)?.remaining).toEqual({low:0,high:0});expect(result.baseline).toEqual({low:10,high:20});
  expect(result.personalized).toEqual({low:10,high:20});expect(result.history).toHaveLength(0);expect(result.active).toBe(false);
 });
});


it('links a resumed assessment to the recovered original answer instead of the resume command',()=>{
 const initial=started();const value=flow();value.revision=3;value.current=1;value.steps[0].status='passed';value.steps[1].status='active';value.lastAssessment=grade;
 value.pendingCheck={id:'check-b',topicId:'lesson-b',question:'说明循环',hinted:false};
 const next=applyModelReply(initial,'继续',{reply:'评估完成',agentRole:'teacher',assessment:grade,learningFlow:value,check:value.pendingCheck,recoveredAnswer:'比较'});
 const evidence=next.profile.evidence.at(-1)!;
 const answer=next.messages.find(m=>m.id===evidence.messageId);
 expect(answer?.text).toBe('比较');expect(answer?.topicId).toBe('lesson-a');
 expect(next.messages.some(m=>m.role==='user'&&m.text==='继续')).toBe(true);
});


it('does not insert a recovered answer from a stale assessment',()=>{
 const initial=started();initial.learningFlow!.revision=5;
 const next=applyModelReply(initial,'继续',{reply:'过时结果',agentRole:'teacher',learningFlow:flow(),assessment:{...grade,checkId:'old'},recoveredAnswer:'不应插入的原答案'});
 expect(next.messages.some(m=>m.text==='不应插入的原答案')).toBe(false);
 expect(next.pendingCheck?.id).toBe('check-a');
});
