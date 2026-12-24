import {describe,it,expect} from 'vitest';
import {applyModelReply,createSession,type Assessment} from './conversation';
import {restorePausedNotebook} from './storage';
const assessment=(topicId:string):Assessment=>({checkId:'check-1',topicId,status:'passed',coverage:1,criticalError:false,basis:'model-generated',feedback:'解释了条件比较。',items:[{index:0,met:true,quote:'比较',reason:'回答依据'}]});
describe('supervisor/subagent learning state',()=>{
 it('persists curriculum and server check across refresh without exposing grading criteria',()=>{
  const initial=createSession({source:''});
  const next=applyModelReply(initial,'讲解条件判断',{reply:'小检查',agentRole:'teacher',check:{id:'check-1',topicId:initial.topics[0].id,question:'解释条件比较',hinted:false}});
  const restored=restorePausedNotebook(JSON.stringify({version:2,current:next,archive:[]}))!.current;
  expect(restored.pendingCheck?.id).toBe('check-1');
  const graded=applyModelReply(restored,'比较',{reply:'本次通过',agentRole:'assessor',assessment:assessment(restored.topics[0].id)});
  expect(graded.profile.evidence.some(e=>e.kind==='mastery'&&e.strength==='verified')).toBe(true);
  expect(graded.topics[0].status).not.toBe('verified');expect(graded.history).toHaveLength(0);
  expect(graded.pendingCheck).toBeNull();expect(graded.messages.at(-1)?.assessment?.checkId).toBe('check-1');
 });
 it('ignores teacher mastery and stale evaluation, while hints do not become independent proof',()=>{
  const initial=createSession({source:''});const topic=initial.topics[0].id;
  const check=applyModelReply(initial,'检查',{reply:'问题',agentRole:'teacher',check:{id:'check-1',topicId:topic,question:'比较？',hinted:true},observation:{kind:'mastery',text:'老师说懂了',coverage:1,criticalError:false}});
  expect(check.profile.evidence).toHaveLength(0);
  const prompted=applyModelReply(check,'比较',{reply:'提示后通过',agentRole:'assessor',assessment:{...assessment(topic),status:'prompted'}});
  expect(prompted.profile.evidence.every(e=>e.strength!=='verified')).toBe(true);
  const stale=applyModelReply(check,'比较',{reply:'已掌握',agentRole:'assessor',assessment:{...assessment(topic),checkId:'old'}});
  expect(stale.profile.evidence).toHaveLength(0);expect(stale.messages.at(-1)?.text).toContain('过时');
 });
 it('keeps planner criteria and pauses on explicit fatigue control',()=>{
  const initial=createSession({source:''});
  const curriculum={goal:'Python',steps:[{title:'变量',goal:'赋值',criteria:['独立赋值'],prerequisites:[]}]};
  const planned=applyModelReply(initial,'学习Python',{reply:'计划',agentRole:'planner',curriculum});
  expect(planned.curriculum).toEqual(curriculum);
  const paused=applyModelReply({...planned,active:true,timerUpdatedAt:Date.now()},'累了',{reply:'暂停',agentRole:'teacher',control:'pause'});
  expect(paused.active).toBe(false);
 });
});

it('portable imports preserve the lesson but require fresh server checks',async()=>{
 const {exportNotebook,importNotebook}=await import('./backup');
 const current=createSession({source:''});current.pendingCheck={id:'server-check',topicId:current.topics[0].id,question:'问题',hinted:false,variant:0};
 const imported=importNotebook(exportNotebook({version:2,current,archive:[]}),{version:2,current:createSession({source:''}),archive:[]});
 expect(imported.notebook.archive[0].pendingCheck).toBeNull();expect(current.pendingCheck.id).toBe('server-check');
});
