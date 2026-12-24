import type { Message } from './conversation';
import type { TaskPlan } from './practice';

const isNotice = (message: Message) => message.role === 'assistant' && message.text.startsWith('我找到了你的相关练习记录。') && (message.provider === '历史实测' || message.provider === '历史实测 + 补估');

// Old refreshes remain in storage; only collapse adjacent automatic notices on screen.
export function presentHistoryNotices(messages: Message[], task?: TaskPlan): Message[] {
 const result: Message[] = [];
 for (const message of messages) {
  if (isNotice(message) && result.length && isNotice(result[result.length - 1])) result.pop();
  result.push(message);
 }
 return result.map(message => {
  if (!isNotice(message) || !task?.historyBasis) return message;
  const estimate = message.text.match(/本次预计还需\s*([\d.]+[–-][\d.]+)\s*分钟/);
  if (!estimate) return message;
  const basis = task.historyBasis;
  const seconds = Math.round(basis.estimatedTotalSeconds ?? basis.lastSeconds);
  const prior = basis.partialTiming && basis.estimatedTotalSeconds !== undefined ? `约${Math.floor(seconds / 60)}分${seconds % 60}秒（含未计时补估）` : `${Math.floor(seconds / 60)}分${seconds % 60}秒`;
  return {...message, text:`我找到了你的相关练习记录。上次练习用时${prior}。\n\n**本次预计还需 ${estimate[1]} 分钟。** 你可以直接开始，后续再按本次表现调整。`};
 });
}

export function presentEstimateReason(reason: string): string {
 return /单题用时|单题耗时|秒\/题|每题1\.5倍|有效计时作答/.test(reason) ? '已根据相关练习和答题表现更新。' : reason;
}
