import type { Session } from './conversation';

// Read existing archives on demand; no model summary or mastery is fabricated.
export function learningReferences(current: Session, text: string, archive: Session[]) {
  const query = [text, current.task?.title || '', ...current.messages.filter(m => m.role === 'user').slice(-2).map(m => m.text)].join(' ').toLowerCase();
  const explicitWords = text.toLowerCase().match(/[a-z][a-z0-9+#.-]{1,}/g) || [];
  const words = explicitWords.length ? explicitWords : query.match(/[a-z][a-z0-9+#.-]{1,}/g) || [];
  const chinese = query.match(/[\u4e00-\u9fff]{2,}/g) || [];
  const terms = [...new Set(words.length ? words : chinese.flatMap(s => Array.from({length:s.length-1}, (_,i) => s.slice(i,i+2))).filter(s => !['我想','学习','继续','下次','今天','之前','上次','想学','一下','开始','这个','什么','我们','语法','基础'].includes(s)))];
  const continuation = /继续|接着|上次|之前|下次/.test(text);
  return archive.filter(s => s.id !== current.id && s.messages.some(m => m.role === 'user') && (!s.learnerId || !current.learnerId || s.learnerId === current.learnerId))
    .map(s => {
      const content = [s.title,s.task?.title,s.task?.goal,...s.messages.map(m => m.text)].join(' ').toLowerCase();
      return {s, score:terms.filter(t => content.includes(t)).length, at:Math.max(s.createdAt,...s.messages.map(m=>m.at))};
    })
    .filter(({score}) => score > 0 || (continuation && terms.length === 0))
    .sort((a,b) => b.score-a.score || b.at-a.at).slice(0,3)
    .map(({s}) => ({sessionId:s.id,title:s.title.slice(0,120),goal:(s.task?.goal || '').slice(0,200),
      excerpts:[...s.messages.filter(m=>m.role==='user').slice(0,1),...s.messages.filter(m=>m.role==='user'||m.provider).slice(-5)]
        .filter((m,i,a)=>a.findIndex(x=>x.id===m.id)===i).map(m=>({role:m.role,text:m.text.slice(0,700)})),
      evidence:s.profile.evidence.filter(e=>e.sessionId===s.id&&!e.disputed).slice(-4).map(e=>({kind:e.kind,strength:e.strength,text:e.text.slice(0,200)}))}));
}
