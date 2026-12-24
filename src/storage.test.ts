import { describe, expect, it, vi } from 'vitest';
import { createSession, sendMessage, setActive } from './conversation';
import {initializeTask, handlePracticeMessage} from './practice';
import { restoreNotebook, restorePausedNotebook, resumeConversation } from './storage';

describe('conversation recovery', () => {
  it('includes elapsed time across refresh and conversation switches without double counting',()=>{
    vi.useFakeTimers();
    try {
      vi.setSystemTime(1000);
      const old=setActive(createSession({source:''}),true);
      const other=createSession({source:''});
      const raw=JSON.stringify({version:2,current:other,archive:[old]});
      vi.setSystemTime(11000);
      const restored=restoreNotebook(raw)!;
      expect(restored.archive[0].seconds).toBe(10);
      vi.setSystemTime(16000);
      const resumed=resumeConversation(restored,old.id);
      expect(resumed.current.seconds).toBe(15);expect(resumed.current.active).toBe(true);
      vi.setSystemTime(21000);
      const paused=setActive(resumed.current,false);
      vi.setSystemTime(51000);
      expect(restoreNotebook(JSON.stringify({version:2,current:paused,archive:[]}))!.current.seconds).toBe(20);
    } finally { vi.useRealTimers(); }
  });
  it('recovers partial timing metadata from the archived original task',()=>{
    let old=initializeTask(createSession({source:''}),{title:'口算',goal:'完成',kind:'arithmetic',totalUnits:5,maxNumber:20,initialLow:1,initialHigh:2});
    old=handlePracticeMessage(old,'直接开始')!;
    old.practice!.records=[{messageId:'one',count:5,correct:5,seconds:0},{messageId:'two',count:5,correct:5,seconds:10}];
    old.history=[{id:'h',sessionId:old.id,topicId:old.topics[0].id,title:'口算',seconds:10,baseline:{low:1,high:2},personalized:{low:1,high:2},at:1,passed:true,disputed:false,evidenceIds:[]}];
    const current=createSession({source:'',history:old.history});
    const saved=restoreNotebook(JSON.stringify({version:2,current,archive:[old]}))!;
    expect(saved.current.history[0].timedAttempts).toBe(5);
    expect(saved.current.history[0].totalAttempts).toBe(10);
  });
  it('resumes the selected conversation with its timer and shared history intact', () => {
    const old=setActive(sendMessage(createSession({source:''}),'旧对话'),true);
    const current=sendMessage(createSession({source:''}),'我喜欢代码');
    const before={version:2 as const,current,archive:[old]};
    const after=resumeConversation(before,old.id);
    expect(after.current.id).toBe(old.id);expect(after.current.active).toBe(true);
    expect(after.current.messages).toEqual(old.messages);expect(after.current.profile).toEqual(current.profile);
    expect(after.archive.map(s=>s.id)).toEqual([current.id]);
    expect(resumeConversation(after,'missing')).toBe(after);
    expect(restoreNotebook(JSON.stringify(after))?.current.id).toBe(old.id);
  });
  it('restores messages, profile, estimates and running timer', () => {
    const current = setActive(sendMessage(createSession(), '我喜欢先看代码'), true);
    const saved = { version: 2, current, archive: [createSession()] };
    const restored = restoreNotebook(JSON.stringify(saved))!;
    expect(restored.current.active).toBe(true);
    expect(restored.current.messages).toEqual(current.messages);
    expect(restored.current.profile).toEqual(current.profile);
    expect(restored.current.baseline).toEqual(current.baseline);
    expect(restored.archive).toHaveLength(1);
  });
  it('rejects broken or incompatible data instead of crashing the chat', () => {
    for (const raw of [null, '{', 'null', '{}', JSON.stringify({ version: 2, current: { schema: 2 }, archive: [] })]) {
      expect(restoreNotebook(raw)).toBeNull();
    }
  });
});


it('database recovery pauses uncertain downtime rather than inventing active time', () => {
  const current=setActive(createSession({source:''}),true,1000);
  const restored=restorePausedNotebook(JSON.stringify({version:2,current,archive:[]}))!;
  expect(restored.current.active).toBe(false);
  expect(restored.current.seconds).toBe(0);
  expect(restored.current.timerUpdatedAt).toBeUndefined();
});
