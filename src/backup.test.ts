import { describe, expect, it } from 'vitest';
import { createSession, setActive } from './conversation';
import { initializeTask, handlePracticeMessage } from './practice';
import { exportNotebook, exportLearningSummary, importNotebook } from './backup';
import type { Notebook } from './storage';
const book = (): Notebook => ({ version: 2, current: createSession(), archive: [] });

describe('portable learning backups', () => {
  it('preserves full task progress and pauses timers without counting time on disk', () => {
    let current = initializeTask(createSession(), { title: '口算', goal: '练习', kind: 'arithmetic', totalUnits: 10, maxNumber: 20, initialLow: 1, initialHigh: 2 });
    current = handlePracticeMessage(current, '直接开始')!;
    current = setActive(current, true, 1000);
    const raw = exportNotebook({ version: 2, current, archive: [] }, 11000);
    const local = book();
    const imported = importNotebook(raw, local);
    expect(imported.added).toBe(1);
    expect(imported.notebook.current).toBe(local.current);
    const restored = imported.notebook.archive[0];
    expect(restored.seconds).toBe(10);
    expect(restored.active).toBe(false);
    expect(restored.practice).toEqual(current.practice);
    expect(restored.messages).toEqual(current.messages);
    expect(restored.estimateVersions).toEqual(current.estimateVersions);
    expect(current.active).toBe(true);
  });
  it('merges idempotently and preserves local corrections on duplicate IDs', () => {
    const local = book();
    const old = structuredClone(local); old.current.title = '旧版本';
    old.archive.push(createSession());
    const raw = exportNotebook(old);
    const first = importNotebook(raw, local);
    expect(first.added).toBe(1);
    expect(first.notebook.current.title).toBe(local.current.title);
    expect(importNotebook(raw, first.notebook).added).toBe(0);
  });
  it('rejects broken, incompatible or malformed nested records without mutation', () => {
    const local = book(); const original = structuredClone(local);
    for (const raw of ['{', 'null', '{}', JSON.stringify({ format: 'time-agent-backup', version: 99 })]) {
      expect(() => importNotebook(raw, local)).toThrow();
    }
    for (const mutate of [
      (s: any) => { s.messages[0].sources = [null]; },
      (s: any) => { s.profile.evidence = [null]; },
      (s: any) => { s.personalized = { low: 10, high: 1 }; },
      (s: any) => { s.topics[0].status = 'invented'; },
      (s: any) => { s.practice = { pending: null }; },
    ]) {
      const data = JSON.parse(exportNotebook(book())); mutate(data.notebook.current);
      expect(() => importNotebook(JSON.stringify(data), local)).toThrow();
    }
    expect(local).toEqual(original);
  });
});


it('exports a readable learning overview without original messages or source text',()=>{
 const local=book();local.current.source='不应导出的原文内容';local.current.messages[0].text='不应导出的聊天内容';
 const summary=exportLearningSummary(local);
 expect(summary).toContain('学习摘要');expect(summary).not.toContain('不应导出的');
 expect(summary).not.toContain('time-agent-backup');expect(summary).toContain('不能用于恢复');
});
