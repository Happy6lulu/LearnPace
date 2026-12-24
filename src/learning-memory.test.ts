import { describe, expect, it } from 'vitest';
import { applyModelReply, createSession } from './conversation';
import { learningReferences } from './learning-memory';
import { restorePausedNotebook } from './storage';

function pythonSession() {
  const session = createSession({source:'',now:100});
  session.title='Python 基本语法';
  session.messages.push(
    {id:'u1',role:'user',text:'我想学 Python，零基础',topicId:session.topics[0].id,at:101},
    {id:'a1',role:'assistant',text:'我们学了变量、条件与 for 循环。下一步练习列表。',provider:'DeepSeek',topicId:session.topics[0].id,at:102},
    {id:'u2',role:'user',text:'累了，下次学',topicId:session.topics[0].id,at:103});
  return session;
}
describe('cross-conversation learning reference',()=>{
  it('recalls unfinished learning and pause after database-style restore',()=>{
    const current=createSession({source:''});
    const restored=restorePausedNotebook(JSON.stringify({version:2,current,archive:[pythonSession()]}))!;
    const refs=learningReferences(restored.current,'继续学 python',restored.archive);
    expect(refs).toHaveLength(1);
    expect(refs[0].excerpts.map(e=>e.text).join(' ')).toContain('下次学');
    expect(refs[0].excerpts.map(e=>e.text).join(' ')).toContain('for 循环');
    expect(restored.current.history).toHaveLength(0);
  });
  it('excludes unrelated subjects, other learners and disputed evidence',()=>{
    const previous=pythonSession();
    previous.profile.evidence.push({id:'bad',sessionId:previous.id,messageId:'u1',topicId:'old',kind:'mastery',text:'掌握全部 Python',strength:'verified',disputed:true,at:104});
    const current=createSession({source:''});
    expect(learningReferences(current,'我想学习 Java', [previous])).toEqual([]);
    expect(learningReferences(current,'python',[previous])[0].evidence).toEqual([]);
    expect(learningReferences(current,'python',[{...previous,learnerId:'someone-else'}])).toEqual([]);
    expect(learningReferences(current,'继续',[previous])).toHaveLength(1);
  });
  it('preserves continuation advice instead of replacing it with a generic introduction',()=>{
    const current=createSession({source:''});
    const next=applyModelReply(current,'继续 Python',{reply:'上次接触了变量和循环，这次继续列表。',learningReference:'Python 基本语法',plan:{title:'Python 列表',goal:'独立使用列表',kind:'learning',initialLow:10,initialHigh:20}});
    expect(next.messages.at(-1)?.text).toContain('这次继续列表');
    expect(next.messages.at(-1)?.text).toContain('已参考之前');
    expect(next.messages.at(-1)?.text).not.toContain('还是刚开始');
    expect(next.history).toHaveLength(0);
    expect(next.topics.some(t=>t.status==='verified')).toBe(false);
  });
});
