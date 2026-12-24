import {describe,it,expect} from 'vitest';
import {presentHistoryNotices,presentEstimateReason} from './history-presentation';
import type {Message} from './conversation';
import type {TaskPlan} from './practice';

describe('concise history presentation',()=>{
 it('collapses only adjacent automatic notices without changing stored messages',()=>{
  const notice=(id:string):Message=>({id,role:'assistant',text:'我找到了你的相关练习记录。计算过程\n\n本次预计还需 0.43–1.14 分钟。',topicId:'t',at:1,provider:'历史实测'});
  const user:Message={id:'user',role:'user',text:'继续',topicId:'t',at:2};
  const messages=[notice('a'),notice('b'),user,notice('c')];
  const task:TaskPlan={title:'口算',goal:'完成',kind:'arithmetic',initialLow:.43,initialHigh:1.14,historyBasis:{sampleIds:['x'],lastSeconds:205,lastAt:1,partialTiming:true,estimatedTotalSeconds:215,baseline:{low:5,high:15}}};
  const shown=presentHistoryNotices(messages,task);
  expect(shown.map(m=>m.id)).toEqual(['b','user','c']);
  expect(shown[0].text).toContain('3分35秒（含未计时补估）');
  expect(shown[0].text).not.toContain('计算过程');
  expect(messages).toHaveLength(4);expect(messages[1].text).toContain('计算过程');
 });
 it('simplifies older calculation descriptions',()=>{
  expect(presentEstimateReason('平均 2 秒/题；每题1.5倍')).not.toContain('秒/题');
  expect(presentEstimateReason('依据本组实际表现更新剩余时间。')).toBe('依据本组实际表现更新剩余时间。');
 });
});
