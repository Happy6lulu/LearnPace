import { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { ArrowUp, ArrowUpRight, BookOpen, Check, ChevronRight, Clock3, Code2, FileText, History, Leaf, Lightbulb, MessageCircle, Paperclip, Pause, Play, Plus, SlidersHorizontal, Sparkles, Sprout, X } from 'lucide-react';
import { correctTime, createSession, disputeEvidence, MASTERY_LABELS, sendMessage, setActive, setStudyMode, startOnFirstQuestion, syncTimer, type Evidence, type Message, type Range, type Session } from './conversation';
import { validateMaterial } from './import';
import { activateMaterial, getImportResult, importLabels, listImports, mergeImportJobs, retryImport, submitImport, type ImportJob } from './material-imports';
import { restorePausedNotebook, resumeConversation, STORAGE_KEY, type Notebook } from './storage';
import { chat } from './api';
import { applyModelReply } from './conversation';
import { handlePracticeMessage } from './practice';
import { presentHistoryNotices } from './history-presentation';
import { exportNotebook, exportLearningSummary, importNotebook, MAX_BACKUP_BYTES } from './backup';
import { ArchiveSync, PENDING_KEY, businessFingerprint, type Status } from './archive-sync';
import { MessageText } from './message-text';
import { Modal } from './modal';
import { PageRangeFields, PageRangeRetry, getPageRange, type PageRange } from './page-range';
import './style.css';
import {learningSeconds} from './study-timing';
import {decodeArchiveJournal} from './archive-journal';

function initialNotebook(): Notebook {
  try {
    const rawPending=localStorage.getItem(PENDING_KEY);
    const pendingCache=rawPending?decodeArchiveJournal(rawPending):undefined;
    const restored = restorePausedNotebook(pendingCache?.latest ? JSON.stringify(pendingCache.latest) : localStorage.getItem(STORAGE_KEY));
    if (restored) return restored;
  } catch { /* Storage can be unavailable; the UI will report save failures. */ }
  return { version: 2, current: createSession({ source: '' }), archive: [] };
}
const range = (value: Range) => `${value.low}–${value.high}`;
const time = (seconds: number) => `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
const date = (value: number) => new Date(value).toLocaleString('zh-CN', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });

function App() {
  const [notebook, setNotebook] = useState(initialNotebook);
  const session = notebook.current;
  const timerFinished=session.learningFlow?.phase==='completed'||!!(session.practice&&session.practice.correct>=session.task!.totalUnits!);
  const notebookRef = useRef(notebook);
  notebookRef.current = notebook;
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [sendingText, setSendingText] = useState('');
  const [streamText, setStreamText] = useState('');
  const [retry, setRetry] = useState<{text:string;shortcut:boolean;requestId:string}|null>(null);
  const [connected, setConnected] = useState(false);
  const [importJobs,setImportJobs]=useState<ImportJob[]>([]);
  const [uploading,setUploading]=useState(false);
  const [selectedFile,setSelectedFile]=useState<File|null>(null);
  const [specifyRange,setSpecifyRange]=useState(false);
  const [pageStart,setPageStart]=useState('');
  const [pageEnd,setPageEnd]=useState('');
  const [importError,setImportError]=useState('');
  const [uploadError,setUploadError]=useState('');
  const uploadAttempt=useRef<{file:File;sessionId:string;submissionId:string;range?:PageRange}|null>(null);
  useEffect(() => { fetch('/api/status').then(r => r.json()).then(d => setConnected(d.configured === true)).catch(() => setConnected(false)); }, []);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [mobileInsights, setMobileInsights] = useState(false);
  const [modal, setModal] = useState<'source' | 'upload' | 'history' | 'time' | null>(null);
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [viewSession, setViewSession] = useState<Session | null>(null);
  const [reading, setReading] = useState(false);
  const [timeInput, setTimeInput] = useState('');
  const [syncError,setSyncError]=useState('');
  const [dbStatus,setDbStatus] = useState<Status>('loading');
  const [dbReady,setDbReady] = useState(false);
  const database = useRef<ArchiveSync | null>(null);
  const fingerprint = useRef('');
  const bottom = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const pending = useRef(false);
  const timeout = useRef<ReturnType<typeof setTimeout> | null>(null);
  const currentRef = useRef(session);
  currentRef.current = session;

  function change(fn: (s: Session) => Session) {
    setNotebook(old => ({ ...old, current: fn(old.current) }));
  }
  async function connectDatabase() {
    database.current = new ArchiveSync(localStorage,(status,message) => {setDbStatus(status);setSyncError(message||'');});
    try {
      const restored = await database.current.initialize(notebookRef.current);
      setNotebook(restored); setDbReady(true);
    } catch { /* Keep legacy data visible and exportable; do not fake a successful migration. */ }
  }
  useEffect(() => { void connectDatabase(); }, []);
  useEffect(() => {
    if (!dbReady) return;
    const next = businessFingerprint(notebook);
    if (next !== fingerprint.current) { fingerprint.current=next; database.current?.enqueue(notebook); }
  },[notebook,dbReady]);
  useEffect(() => {
    if (!dbReady) return;
    const checkpoint=setInterval(() => {
      if (notebookRef.current.current.active) database.current?.enqueue(notebookRef.current);
    },15000);
    function checkpointNow() { database.current?.enqueue(notebookRef.current); void database.current?.flush(); }
    window.addEventListener('pagehide',checkpointNow);
    return () => {clearInterval(checkpoint);window.removeEventListener('pagehide',checkpointNow);};
  },[dbReady]);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }); }, [session.messages.length, busy, session.id]);
  useEffect(() => { if (streamText) bottom.current?.scrollIntoView({ block: 'end' }); }, [streamText]);
  useEffect(() => {
    function visibility() { if (dbReady) change(s => setStudyMode(s, {hidden:document.hidden})); }
    document.addEventListener('visibilitychange', visibility);
    const interval = setInterval(() => {
      if (!dbReady || !currentRef.current.active) return;
      change(s => syncTimer(s));
    }, 1000);
    return () => {
      clearInterval(interval);
      if (timeout.current) clearTimeout(timeout.current);
      document.removeEventListener('visibilitychange', visibility);
    };
  }, [dbReady]);

  useEffect(() => {
    if(!dbReady)return;
    let stopped=false;let scheduled:ReturnType<typeof setTimeout>;
    async function poll(){
      try{const jobs=await listImports();if(!stopped){setImportJobs(old=>mergeImportJobs(old,jobs));setImportError('');}}
      catch(e){if(!stopped)setImportError(e instanceof Error?e.message:'无法读取资料任务。');}
      finally{if(!stopped)scheduled=setTimeout(poll,2500);}
    }
    void poll();return()=>{stopped=true;clearTimeout(scheduled);};
  },[dbReady]);

  function timedSnapshot() {
    return syncTimer(currentRef.current);
  }
  function send(value = draft, shortcut = false, requestId:string = crypto.randomUUID()) {
    const text = value.trim();
    if (!dbReady || dbStatus==='conflict' || dbStatus==='error' || !text || pending.current || text.length > 6000) return;
    const snapshot = startOnFirstQuestion(timedSnapshot());
    const local = handlePracticeMessage(snapshot, text);
    if (local) {
      change(() => local);
      if (!shortcut) setDraft('');
      setRetry(null); setError(''); setNotice('');
      return;
    }
    pending.current = true;
    change(() => setStudyMode(snapshot,{waiting:true,hidden:document.hidden}));
    setBusy(true);
    if (!shortcut) setDraft('');
    setSendingText(text);
    setStreamText('');
    setRetry(null);
    setError('');
    setNotice('');
    (async () => {
      try {
        await database.current?.ensureSaved();
        const response = await chat(snapshot, text, notebook.archive, setStreamText, requestId);
        change(s => {
          return applyModelReply(syncTimer(s), text, response);
        });
        setError('');
      } catch (e) {
        if (!shortcut) setDraft(current => current || text);
        setRetry({text,shortcut,requestId});
        setError(e instanceof Error ? e.message : '回复失败，内容已保留，可以重试。');
      } finally {
        change(s => setStudyMode(s,{waiting:false,hidden:document.hidden}));
        pending.current = false; setBusy(false); setSendingText(''); setStreamText('');
      }
    })();
  }

  function openModal(which: typeof modal) {
    change(() => timedSnapshot());
    setError('');
    setModal(which);
    if (which === 'upload') setError('');
    if (which === 'time') setTimeInput((session.seconds / 60).toFixed(1));
  }
  async function recoverSync(){
    try{
      const restored=await database.current?.recover();
      if(restored){setNotebook(restored);setDbReady(true);setNotice('未保存内容已恢复为独立记录，原始用时和数据库记录均保留，可以继续学习。');}
    }catch(e){setDbStatus('error');setSyncError(e instanceof Error?e.message:'恢复失败，请重试。');}
  }
  function startNewChat() {
    if (!dbReady || pending.current || reading) return;
    setNotebook(old => ({
      version: 2,
      current: createSession({ source: '', history: old.current.history, priorProfile: old.current.profile }),
      archive: [...old.archive, syncTimer(old.current)],
    }));
    setModal(null); setEvidence(null); setViewSession(null);
    setDraft(''); setError(''); setNotice(''); setRetry(null);
    setMobileInsights(false);
    input.current?.focus();
  }
  async function upload(file?:File) {
    if(uploading)return;
    if(file){
      try{validateMaterial(file.name,file.size);}catch(e){setUploadError((e as Error).message);return;}
      let range:PageRange|undefined;
      try{if(specifyRange&&/\.pdf$/i.test(file.name))range=getPageRange(pageStart,pageEnd);}catch(e){setUploadError((e as Error).message);return;}
      uploadAttempt.current={file,sessionId:notebookRef.current.current.id,submissionId:crypto.randomUUID(),range};
    }
    const attempt=uploadAttempt.current;if(!attempt)return;
    setUploading(true);setUploadError('');
    try{
      database.current?.enqueue(notebookRef.current);
      await database.current?.ensureSaved();
      const job=await submitImport(attempt.file,attempt.sessionId,attempt.submissionId,attempt.range);
      setImportJobs(old=>mergeImportJobs(old,[job]));uploadAttempt.current=null;setSelectedFile(null);
      setNotice('文件已保存，后台正在处理。可关闭弹窗、切换对话或稍后在资料任务中查看。');
    }catch(e){setUploadError(e instanceof Error?e.message:'上传失败，可以重试本次提交。');}
    finally{setUploading(false);}
  }
  async function retryMaterial(job:ImportJob,range?:PageRange){
    try{const updated=await retryImport(job,range);setImportJobs(old=>mergeImportJobs(old,[updated]));setUploadError('');}
    catch(e){setUploadError(e instanceof Error?e.message:'任务重试失败。');}
  }
  async function openMaterial(job:ImportJob){
    const selected=notebookRef.current.current.id;
    setReading(true);setUploadError('');
    try{
      const result=await getImportResult(job.id);
      if(notebookRef.current.current.id!==selected){setNotice('资料已就绪，请在资料任务中再次选择开始学习。');return;}
      setNotebook(old=>activateMaterial({...old,current:syncTimer(old.current)},result));
      setModal(null);setDraft('');setRetry(null);setNotice('已打开这份资料的学习对话。');
    }catch(e){setUploadError(e instanceof Error?e.message:'读取资料失败。');}
    finally{setReading(false);}
  }
  function showEvidence(item: Evidence) {
    change(s => syncTimer(s));
    setEvidence(item);
  }
  function evidenceMessage(item: Evidence): Message | undefined {
    const owner = [session, ...notebook.archive].find(s => s.id === item.sessionId);
    return owner?.messages.find(m => m.id === item.messageId);
  }
  function dispute(item: Evidence) {
    change(s => disputeEvidence(s, item.id));
    setEvidence(null);
    setNotice('已保留你的纠正。这条判断将暂停用于画像和后续估时校准。');
  }
  function downloadSummary(){
    const url=URL.createObjectURL(new Blob([exportLearningSummary(notebook)],{type:'text/markdown;charset=utf-8'}));
    const link=document.createElement('a');link.href=url;link.download='学习摘要.md';link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function downloadBackup() {
    const blob = new Blob([exportNotebook(notebook)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url; link.download = `time-agent-${new Date().toISOString().slice(0, 10)}.json`;
    link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    setNotice('学习档案已导出，包含资料、对话及画像。');
  }
  async function uploadBackup(file?: File) {
    if (!file || pending.current) return;
    setReading(true); setError('');
    try {
      if (file.size > MAX_BACKUP_BYTES) throw new Error('档案超过 20 MB。');
      const result = importNotebook(await file.text(), notebookRef.current);
      // Persist before replacing in-memory state so a storage failure preserves existing records.
      database.current?.enqueue(result.notebook);
      setNotebook(result.notebook);
      setNotice(`已导入 ${result.added} 段对话，重复对话保留本机版本。可在历史中打开，导入计时已暂停。`);
    } catch (e) { setError(e instanceof Error ? e.message : '导入失败，现有记录未改变。'); }
    finally { setReading(false); }
  }
  function toggleTimer() {
    if (!dbReady || dbStatus==='error' || dbStatus==='conflict') return;
    if(timerFinished)return;
    const snapshot = timedSnapshot();
    change(() => setActive(snapshot, !snapshot.active)); setNotice('');
  }

  const topic = session.topics[session.currentTopic];
  const flow=session.learningFlow;
  const flowIds=new Set([...(flow?.steps||[]),...(flow?.returnTo?.steps||[])].map(s=>s.id));
  const shownTopics=flow?session.topics.filter(t=>flowIds.has(t.id)):session.topics;
  const profile = session.profile.evidence;
  const preferences = profile.filter(e => e.kind === 'preference');
  const observations = profile.filter(e => e.kind !== 'preference');
  const busyUI = busy || reading || !dbReady || dbStatus==='error' || dbStatus==='conflict';
  const controls = [
    { text: '带我学', icon: BookOpen }, { text: '换种解释', icon: Lightbulb },
    { text: '举个代码例子', icon: Code2 }, { text: '检查理解', icon: Check },
  ];

  return <div className="app">
    <nav className="rail" aria-label="对话导航">
      <div className="logo"><Clock3 size={23} /></div>
      <button className="current" aria-label="当前学习对话" onClick={() => { input.current?.focus(); setMobileInsights(false); }}><MessageCircle size={20} /></button>
      <button aria-label="开始新对话" disabled={busyUI} onClick={startNewChat}><Plus size={20} /></button>
      <button aria-label="查看对话历史" disabled={busyUI} onClick={() => openModal('history')}><History size={19} /></button>
      <div className="rail-bottom"><Leaf size={17} color="#9bad86" /><span className="user-avatar">我</span></div>
    </nav>
    <div className="page">
      <header className="topbar"><div className="top-left"><div className="brand">Time Agent</div><span className="demo">{connected ? 'DeepSeek' : '等待配置'}</span></div><div className="top-actions"><button onClick={()=>openModal('upload')}>资料任务{importJobs.some(j=>!['ready','failed'].includes(j.status))?' · 处理中':''}</button><button disabled={busyUI} onClick={startNewChat}><Plus size={15} />新对话</button><button aria-label="查看学习画像与估时" onClick={() => setMobileInsights(!mobileInsights)}><SlidersHorizontal size={16} />画像与估时</button></div></header>
      <div className="layout">
        <main className="chat">
          <div className="chat-heading"><div><h1>{session.title}</h1><p>一起聊懂，按你的节奏。</p></div><div className="heading-tools"><button className={`session-clock ${session.active && !session.studyTiming?.hidden ? 'running' : ''}`} disabled={timerFinished} aria-label={timerFinished?'本次学习已结束':session.active ? '暂停学习计时' : '开始学习计时'} onClick={toggleTimer} title="学习用时包含前台等待回复；后台和手动暂停不计入。点击可暂停或继续。"><Clock3 size={15}/><span>学习 <strong>{time(learningSeconds(session))}</strong></span>{session.active ? <Pause size={13}/> : <Play size={13}/>}</button>{session.source && <button className="source-chip" disabled={busyUI} onClick={() => openModal('source')}><FileText size={13} /><span>查看学习资料</span><ChevronRight size={12} /></button>}</div></div>
          <div className="messages" role="log" aria-label="学习对话" aria-live="polite">

            {presentHistoryNotices(session.messages, session.task).map(message => <div className={`message ${message.role}`} key={message.id} id={`message-${message.id}`}>
              {message.role === 'user' ? <div className="user-bubble">{message.text}</div> : <><div className="agent-avatar"><Sparkles size={15} /></div><div><div className="author">Time Agent{message.provider && <span>{message.provider}</span>}</div><MessageText text={message.text} />{message.sources?.filter(source => /^https:\/\//i.test(source.url) || source.url === '').map((source, index) => <p key={`${source.url}:${source.path}:${index}`}>{source.url ? <a className="citation" href={source.url} target="_blank" rel="noreferrer"><FileText size={11} /> {source.path} ↗</a> : <span className="citation"><FileText size={11} /> {source.path}</span>}</p>)}{message.source && <button className="citation" disabled={busyUI} onClick={() => openModal('source')}><FileText size={11} />{message.source.split('\n')[0]}</button>}{!!message.evidenceIds?.length && <button className="change-note" onClick={() => { const item = profile.find(e => message.evidenceIds?.includes(e.id)); if (item) showEvidence(item); }}><Sprout size={13} />这次对话为学习画像补充了依据 <ArrowUpRight size={12} /></button>}</div></>}
            </div>)}
            {session.messages.length <= 1 && <div className="starter-cards"><button className="starter-card" disabled={busyUI} onClick={() => send('带我学', true)}><span><BookOpen size={16} />从第一个概念开始</span><small>一步步讲解，哪里没懂随时打断。</small></button><button className="starter-card" disabled={busyUI} onClick={() => send(session.isSample ? '为什么会发生哈希冲突？' : '请直接解释这份资料的核心内容')}><span><MessageCircle size={16} />从我的问题开始</span><small>{session.isSample ? '为什么会发生哈希冲突？' : '先聊聊资料里的核心内容。'}</small></button></div>}
            {busy && <div className="message user"><div className="user-bubble">{sendingText}</div></div>}
            {busy && streamText && <div className="message assistant"><div className="agent-avatar"><Sparkles size={15}/></div><div><div className="author">Time Agent</div><MessageText text={streamText}/></div></div>}
            {busy && <div className="live-note" role="status">{streamText ? '正在生成…' : 'Time Agent 正在整理回复…'}</div>}
            <div ref={bottom} />
          </div>
          <div className="composer-area">
            {(dbStatus==='error'||dbStatus==='conflict') && <div className="error" role="alert">{syncError||(dbStatus==='conflict'?'学习记录同步冲突，请恢复后继续。':'学习记录暂时无法保存，请重试。')}{dbStatus==='error' && <button onClick={() => {if(dbReady)void database.current?.retry();else void connectDatabase();}}>重试</button>}<button onClick={()=>void recoverSync()}>恢复记录并继续</button><button onClick={downloadBackup}>完整备份（可选）</button><button onClick={() => {downloadBackup();localStorage.removeItem(PENDING_KEY);window.location.reload();}}>完整备份后重新加载</button></div>}
            {notice && <div className="notice" role="status">{notice}</div>}
            {error && !modal && <div className="error" role="alert">{error}{retry && <button type="button" disabled={busy} className="retry-button" onClick={() => send(retry.text, retry.shortcut, retry.requestId)}>重试发送</button>}</div>}
            <div className="quick-actions">{session.practice && !session.practice.pending.length && session.practice.correct < session.task!.totalUnits! && <><button disabled={busyUI} onClick={() => send(session.practice!.completed ? '继续' : '先摸底', true)}>{session.practice.completed ? '继续下一组' : '先摸底（计入总题数）'}</button>{session.practice.completed === 0 && <button disabled={busyUI} onClick={() => send('直接开始',true)}>直接开始</button>}</>}{controls.map(({ text, icon: Icon }) => <button disabled={busyUI} key={text} onClick={() => send(text, true)}><Icon size={12} />{text}</button>)}<button disabled={busyUI} onClick={() => send('跳过这个知识点', true)}>跳过这一点</button></div>
            <form className="composer" onSubmit={e => { e.preventDefault(); send(); }}>
              <textarea ref={input} aria-label="发送学习消息" placeholder="发消息，或上传一份想学的资料…" value={draft} maxLength={6000} rows={2} onChange={e => setDraft(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
              <div className="composer-tools"><button type="button" className="attach" disabled={busyUI} onClick={() => openModal('upload')}><Paperclip size={18} />上传资料</button><span>Enter 发送 · Shift + Enter 换行</span><button className="send" aria-label="发送消息" type="submit" disabled={!draft.trim() || busyUI}><ArrowUp size={18} /></button></div>
            </form>
            <p className="composer-foot">内容由 AI 生成 · 上传资料将交给 DeepSeek 阅读</p>
          </div>
        </main>
        {mobileInsights && <button className="insight-scrim" aria-label="关闭学习画像遮罩" onClick={() => setMobileInsights(false)} />}
        <aside className={`insights ${mobileInsights ? 'mobile-open' : ''}`} aria-label="学习画像与估时">
          <div className="insight-heading"><h2>这次，按你的节奏</h2><span className="live-badge"><i />随学习更新</span><button className="close-mobile" aria-label="收起学习画像" onClick={() => setMobileInsights(false)}><X size={16} /></button></div>
          <section className="time-card">
            <span className="small-label">完成当前目标，预计用时</span><strong className="time-value">{session.durationForecast ? range(session.durationForecast) : '暂无模型预测'}{session.durationForecast && <small>分钟</small>}</strong>
            <p className="time-basis">{session.durationForecast?.reason || '提出学习目标后会生成预测。'}</p>{session.practice && <p className="time-basis" style={{marginTop:10}}>进度 {session.practice.completed}/{session.task!.totalUnits} · 首次正确 {session.practice.firstCorrect} · 待订正 {session.practice.mistakes.length}</p>}
            <div className="time-divider" />
            <div className="time-line"><span>学习用时（含前台等待回复）</span><strong>{time(learningSeconds(session))}</strong></div>
            <details><summary>计时详情</summary><div className="time-line"><span>累计用时（含后台）</span><strong>{time(session.seconds)}</strong></div>{session.studyTiming&&<><div className="time-line"><span>其中：前台等待回复</span><strong>{time(session.studyTiming.waitingSeconds)}</strong></div><div className="time-line"><span>后台停留（不计入学习）</span><strong>{time(session.studyTiming.hiddenSeconds)}</strong></div>{session.studyTiming.unclassifiedSeconds>0&&<p className="profile-empty">旧口径或未分类时间未计入当前学习用时。</p>}</>}</details>
            {(session.studyTiming?.uncertain||session.studyTiming?.basis==='foreground-nonwaiting-v1')&&<p className="profile-empty">存在旧口径或不确定计时，本次不作为可靠耗时样本。</p>}
            {session.durationForecast&&<p className="profile-empty">{session.durationForecast.sampleCount?`本次估时参考 ${session.durationForecast.sampleCount} 条个人有效记录`:'缺少个人历史依据 · 当前为模型初步估计'}</p>}
            <button className="timer-action" disabled={timerFinished} onClick={toggleTimer}>{session.active ? <Pause size={13} /> : <Play size={13} />}{timerFinished?'本次学习已结束':session.active ? '暂停学习计时' : '开始 / 继续计时'}</button>
            <p className="time-help">发送第一个问题后自动开始。前台等待模型回复计入学习用时；切到后台或手动暂停时不增加。</p>
            <button className="link" disabled={busyUI} onClick={() => openModal('time')}>修正累计用时</button>
          </section>
          <section className="insight-section"><h3><Sprout size={16} />对你的了解，正在形成</h3><p className="profile-empty">只记录有依据的学习表现，<br />每一条判断，你都可以纠正。</p>
            {flow&&<p className="profile-empty">{flow.returnTo?'正在补充前置知识 · ':''}{({teaching:'教学中','awaiting-answer':'等待你的独立作答',remediation:'针对薄弱点补学',replanning:'调整补学计划',paused:'已暂停，发送“继续”恢复',completed:'本轮计划已结束'})[flow.phase]}<br/>当前第 {flow.current+1}/{flow.steps.length} 步 · 已独立验证 {flow.steps.filter(s=>s.status==='passed').length} 步</p>}
            {shownTopics.map(t => <div className="knowledge" key={t.id}><span title={t.title}>{t.title}</span><span className={`state ${t.status}`}>{MASTERY_LABELS[t.status]}</span></div>)}
            {observations.slice(-4).map(item => <div className={`profile-observation ${item.disputed ? 'disputed' : ''}`} key={item.id}><p>{item.text}</p><small>{item.kind === 'effectiveness' ? '教学效果' : item.kind === 'misconception' ? '具体理解误区' : item.kind === 'foundation' ? '当前基础（用户自述）' : '掌握证据'} · {item.disputed ? '有争议，暂停采用' : item.strength === 'verified' ? '独立检查证据' : item.strength === 'self-report' ? '自述待验证' : '过程观察'}</small><div className="evidence-actions"><button onClick={() => showEvidence(item)}>查看对话依据 ↗</button><button disabled={item.disputed || busyUI} onClick={() => dispute(item)}>判断不准确</button></div></div>)}
          </section>
          <section className="insight-section"><h3><Lightbulb size={15} />适合你的讲解方式</h3>{preferences.length ? preferences.slice(-2).map(item => <div className={`profile-observation ${item.disputed ? 'disputed' : ''}`} key={item.id}><p>{item.text}</p><small>你明确表达的偏好 · 效果需要独立验证{item.disputed ? ' · 已标记争议' : ''}</small><div className="evidence-actions"><button onClick={() => showEvidence(item)}>查看依据 ↗</button><button disabled={item.disputed || busyUI} onClick={() => dispute(item)}>纠正</button></div></div>) : <p className="profile-empty">还在了解中。你可以告诉我：<br />“我更喜欢看例子”或“用代码解释”。</p>}</section>
          <section className="insight-section"><details><summary>跨次学习记忆</summary><p className="profile-empty" style={{ marginTop: 12 }}>完成后的有效耗时可作为未来预测的参考。</p>{session.history.map(h => <div className="history-item" key={h.id}><p>{h.title} · {(h.seconds / 60).toFixed(1)} 分钟</p><p>{h.calibrationEligible === false ? '保留原记录，可靠性条件不足，暂停校准' : h.disputed ? '有争议，已排除' : !h.passed ? '证据待复核，暂停校准' : h.timeValid === false ? '耗时归属不确定，不用于校准' : h.seconds <= 0 ? '无有效耗时，不用于校准' : '已验证完成（演示）'} · {date(h.at)}</p></div>)}</details></section>
          <p className="insight-footer">画像帮助调整教法，合格耗时帮助校准预测。<br />准确度是否提高，需要真实学习记录验证。</p>
        </aside>
      </div>
    </div>
    {modal === 'source' && <Modal title="当前学习资料" close={() => setModal(null)}><p>{session.title} · 当前讨论：{topic.title}</p><pre>{session.source}</pre><p>讲解以这里的原文为依据；代码和类比属于示例补充，不伪装成资料内容。</p></Modal>}
    {modal === 'upload' && <Modal title="资料与后台任务" close={() => setModal(null)}>
      <p>默认导入全文，也可自行指定 PDF 页码范围。全文过长或提取超时后需指定范围才能继续。文件保存后可关闭弹窗，后台继续处理。</p>
      <label className="file-label">Word（.docx）、文字 PDF、TXT、Markdown · 最大 500 MB<input type="file" accept=".docx,.md,.txt,.pdf" disabled={uploading||!dbReady} onChange={e=>{setSelectedFile(e.target.files?.[0]||null);setSpecifyRange(false);setPageStart('');setPageEnd('');setUploadError('');uploadAttempt.current=null;e.target.value='';}} /></label>
      {selectedFile&&<div><p>已选择：{selectedFile.name}</p>{/\.pdf$/i.test(selectedFile.name)&&<><label className="range-option"><input type="checkbox" checked={specifyRange} disabled={uploading} onChange={e=>setSpecifyRange(e.target.checked)}/>指定页码范围（可选，默认全文）</label>{specifyRange&&<PageRangeFields start={pageStart} end={pageEnd} onChange={(a,b)=>{setPageStart(a);setPageEnd(b);}}/>}</>}<button className="primary" disabled={uploading||!dbReady} onClick={()=>void upload(selectedFile)}>上传并处理</button></div>}
      {uploading && <p role="status">上传中… 文件正在保存</p>}
      {uploadError && <div className="error" role="alert">{uploadError}{uploadAttempt.current&&!uploading&&<button onClick={()=>void upload()}>重试本次上传</button>}</div>}
      {importError && <p className="error" role="alert">{importError} 将自动重新查询。</p>}
      <div className="import-jobs">{importJobs.map(job=><article className="import-job" key={job.id}>
        <div><strong>{job.title||job.filename}</strong><span role="status">{importLabels[job.status]}</span></div>
        <small>{job.filename} · 提交于 {date(job.createdAt)} · 原对话：{[session,...notebook.archive].find(s=>s.id===job.originSessionId)?.title||'历史对话'}</small>
        {job.pageStart&&<small>学习范围：PDF 第 {job.pageStart}–{job.pageEnd} 页</small>}
        {job.summary&&<p>{job.summary}</p>}{job.error&&<p className="error">{job.error}{job.status==='queued'?'（等待自动重试）':''}</p>}
        {job.status==='ready'&&<button className="primary" disabled={busyUI} onClick={()=>void openMaterial(job)}>开始学习</button>}
        {job.status==='failed'&&(job.rangeRequired?<PageRangeRetry key={`${job.id}-${job.stateVersion}`} onRetry={range=>retryMaterial(job,range)}/>:<button className="secondary" onClick={()=>void retryMaterial(job)}>重试失败阶段</button>)}
      </article>)}</div>
    </Modal>}
    {modal === 'history' && <Modal title="过去的学习对话" close={() => setModal(null)}><div className="dialog-actions"><button className="secondary" disabled={busyUI} onClick={downloadSummary}>导出学习摘要</button><button className="secondary" disabled={busyUI} onClick={downloadBackup}>完整备份（含全部对话）</button><label className="file-label">导入完整备份<input type="file" accept=".json" disabled={busyUI} onChange={e => { void uploadBackup(e.target.files?.[0]); e.target.value = ''; }} /></label></div><p>学习摘要仅导出学习概览；完整备份包含全部资料原文、对话、画像及耗时，用于恢复。导入后加入历史，同 ID 保留本机版本。</p>{reading && <p role="status">正在校验并导入…</p>}{error && <div className="error" role="alert">{error}</div>}{notebook.archive.length === 0 ? <p>还没有归档对话。开启新对话后，这段学习会保留在这里。</p> : <div className="session-list">{[...notebook.archive].reverse().map(s => <button key={s.id} disabled={busyUI} onClick={() => { setNotebook(old => { const restored=resumeConversation(old, s.id); return restored; }); setModal(null); setDraft(''); setError(''); setNotice('已恢复历史对话，计时处于暂停状态。'); setRetry(null); setMobileInsights(false); }}><span>{s.title}<small>{date(s.createdAt)} · {s.messages.length} 条消息 · 有效学习 {time(s.seconds)}</small></span><ChevronRight size={15} /></button>)}</div>}</Modal>}
    {modal === 'time' && <Modal title="修正本次有效学习时间" close={() => setModal(null)}><p>仅填写真正用于阅读、思考和讨论的时间。修正会保留前后记录；如果已学习多个知识点，无法确定各自耗时，相关历史样本将暂停用于校准。</p><label>累计有效分钟<input type="number" min="0" max="1440" step="0.1" value={timeInput} onChange={e => setTimeInput(e.target.value)} /></label>{session.corrections.map((c, i) => <p key={i}>{date(c.at)}：{time(c.before)} → {time(c.after)}</p>)}<div className="dialog-actions"><button className="primary" disabled={!timeInput.trim() || !Number.isFinite(Number(timeInput)) || Number(timeInput) < 0 || Number(timeInput) > 1440} onClick={() => { change(s => correctTime(s, Math.round(Number(timeInput) * 60))); setModal(null); setNotice('有效耗时已修正，原记录与修正痕迹已保留。'); }}>保存修正</button></div></Modal>}
    {evidence && <Modal title="这条判断，从哪里来" close={() => setEvidence(null)}><p>{evidence.text}</p><p>关联知识点：{evidence.topicId} · {date(evidence.at)}</p><blockquote>{evidenceMessage(evidence)?.text || '原对话不在当前浏览器档案中，这条依据暂无法回看。'}</blockquote><p>{evidence.kind === 'preference' ? '这是用户偏好的记录，不直接证明这种教法有效。' : '这只是当前主题下的判断，不是对整体理解能力的评价。'}</p><div className="dialog-actions"><button className="secondary" onClick={() => setEvidence(null)}>关闭</button><button className="primary" disabled={evidence.disputed || busyUI} onClick={() => dispute(evidence)}>{evidence.disputed ? '已记录争议' : '这个判断不准确'}</button></div></Modal>}
    {viewSession && <Modal title={viewSession.title} close={() => setViewSession(null)}><p>历史对话 · {date(viewSession.createdAt)}</p>{viewSession.messages.map(m => <div className="history-item" key={m.id}><p>{m.role === 'user' ? '我' : 'Time Agent'}</p><MessageText text={m.text} /></div>)}</Modal>}
  </div>;
}

createRoot(document.getElementById('root')!).render(<App />);
