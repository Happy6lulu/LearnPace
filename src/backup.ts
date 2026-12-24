import { syncTimer } from './conversation';
import {learningSeconds} from './study-timing';
import { restoreNotebook, type Notebook } from './storage';

export const MAX_BACKUP_BYTES = 20 * 1024 * 1024;

// A portable snapshot must never accrue time while it sits on disk.
export function exportNotebook(book: Notebook, now = Date.now()): string {
  const snapshot = (s: Notebook['current']) => ({ ...syncTimer(s, now), active: false, timerUpdatedAt: now });
  return JSON.stringify({ format: 'time-agent-backup', version: 1, exportedAt: now,
    notebook: { version: 2, current: snapshot(book.current), archive: book.archive.map(snapshot) } }, null, 2);
}

export function importNotebook(raw: string, existing: Notebook): { notebook: Notebook; added: number } {
  if (new TextEncoder().encode(raw).byteLength > MAX_BACKUP_BYTES) throw new Error('档案超过 20 MB，请选择较小的备份文件。');
  let envelope;
  try { envelope = JSON.parse(raw); } catch { throw new Error('文件不是有效的 JSON 备份。'); }
  if (envelope?.format !== 'time-agent-backup' || envelope.version !== 1) throw new Error('不支持的备份格式或版本。');
  // Pause before recovery: restoreNotebook normally accounts for time since its last checkpoint.
  const payload = envelope.notebook;
  if (payload?.current) payload.current.active = false;
  if (Array.isArray(payload?.archive)) for (const s of payload.archive) if (s && typeof s === 'object') s.active = false;
  const restored = restoreNotebook(JSON.stringify(payload));
  if (!restored) throw new Error('档案内容不完整或损坏，现有记录未改变。');
  const incoming = [restored.current, ...restored.archive];
  // Portable files do not carry server-owned rubrics or evaluation leases.
  for(const session of incoming){delete session.learningFlow;delete session.durationForecast;if(session.pendingCheck?.id)session.pendingCheck=null;}
  const ids = new Set([existing.current.id, ...existing.archive.map(s => s.id)]);
  const added = incoming.filter(s => { if (ids.has(s.id)) return false; ids.add(s.id); return true; });
  return { notebook: { ...existing, archive: [...existing.archive, ...added] }, added: added.length };
}


// A human-readable learning report, deliberately excluding transcripts and source text.
export function exportLearningSummary(book:Notebook,now=Date.now()):string {
 const sessions=[...book.archive,book.current];
 const lines=['# 学习摘要',`导出时间：${new Date(now).toLocaleString('zh-CN')}`,''];
 for(const s of sessions){
  lines.push(`## ${s.title}`,`学习用时（含前台等待回复）：${(learningSeconds(s)/60).toFixed(1)} 分钟`,`累计用时（含后台）：${(s.seconds/60).toFixed(1)} 分钟`);
  for(const t of s.topics)lines.push(`- ${t.title}：${t.status==='verified'?'已验证掌握':t.status==='prompted'?'提示下理解':t.status==='needs-verification'?'待复核':'尚待验证'}`);
  const latest=s.estimateVersions.at(-1);
  if(latest)lines.push(`预计剩余：${latest.remaining.low}–${latest.remaining.high} 分钟`);
  lines.push('');
 }
 lines.push('本文件为学习概览，不含完整对话、资料原文或逐条画像，不能用于恢复会话。');
 return lines.join('\n');
}
