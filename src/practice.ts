import { addStats, emptyStats, questionStats } from './estimate-quality';
import type { Session } from './conversation';
import { arithmeticSignature } from './history-estimate';
import {learningSeconds,STUDY_TIMING_BASIS} from './study-timing';

export type Operations = 'add-subtract'|'multiply-divide'|'add'|'subtract'|'multiply'|'divide';
export type TaskPlan = { operations?:Operations; title:string; goal:string; kind:'arithmetic'|'learning'; totalUnits?:number|null; maxNumber?:number|null; initialLow:number; initialHigh:number; historyBasis?:{algorithmVersion?:string;sampleWeights?:{id:string;weight:number;unusual:boolean}[];sampleIds:string[];lastSeconds:number;lastAt:number;lastCount?:number;lastMax?:number;related?:boolean;partialTiming?:boolean;estimatedTotalSeconds?:number;missingAttempts?:number;baseline:{low:number;high:number}} };
export type Question = { id:string; expression:string; answer:number; correction:boolean };
export type Practice = { completed:number; correct:number; firstCorrect:number; pending:Question[]; mistakes:Question[]; lastSeconds:number; measuredSeconds:number; timingAdjusted?:boolean; records:{messageId:string; count:number; correct:number; seconds:number}[] };

export function arithmeticOperations(plan:TaskPlan):Operations {
 if(plan.operations)return plan.operations;
 const text=plan.title+' '+plan.goal;
 return /乘/.test(text)&&/除/.test(text)?'multiply-divide':/乘/.test(text)?'multiply':/除/.test(text)?'divide':'add-subtract';
}
export function repairPracticeMismatch(state:Session):Session {
 if(!state.practice||state.task?.kind!=='arithmetic')return state;
 const operations=arithmeticOperations(state.task);
 const start=state.practiceRepairs?.at(-1)?.throughMessage || 0;
 const expected=operations==='multiply-divide'?/[×÷]/:operations==='multiply'?/×/:operations==='divide'?/÷/:operations==='add'?/\+/:operations==='subtract'?/−/:/[+−]/;
 const invalid=state.messages.slice(start).some(m=>m.role==='assistant'&&!m.provider&&/开始这一组|先订正这一组/.test(m.text)&&m.text.split('\n').filter(line=>/^\d+\./.test(line)).some(line=>!expected.test(line)));
 if(!invalid)return state;
 const s=structuredClone(state),now=Date.now();
 s.practiceRepairs=[...(s.practiceRepairs||[]),{at:now,throughMessage:s.messages.length,reason:'程序题型与任务不一致，旧题组及评分作废，不用于估时。',previous:structuredClone(s.practice!)}];
 s.practice={completed:0,correct:0,firstCorrect:0,pending:[],mistakes:[],lastSeconds:s.seconds,measuredSeconds:0,records:[]};
 s.task!.operations=operations;
 s.history=s.history.map(h=>h.sessionId===s.id?{...h,passed:false,disputed:true,timeValid:false,calibrationEligible:false}:h);
 s.profile.evidence=s.profile.evidence.map(e=>e.sessionId===s.id&&['mastery','misconception'].includes(e.kind)?{...e,disputed:true}:e);
 s.topics[0].status='learning';
 s.estimateVersions.push({id:crypto.randomUUID(),at:now,usedSeconds:s.seconds,remaining:{...s.personalized},reason:'系统题型错误已纠正，错误题组和评分不用于估时，恢复初始参考区间。',evidenceIds:[]});
 message(s,'assistant','检测到之前的题型与学习目标不一致。旧题组和评分已作废，不计入正确率或速度估计，原对话保留用于追溯。请说“直接开始”，重新生成与目标一致的题目。');
 return s;
}

const id = () => crypto.randomUUID();
function message(s:Session,role:'user'|'assistant',text:string) {
 const m={id:id(),role,text,topicId:s.topics[0].id,at:Date.now()}; s.messages.push(m); return m;
}
export function initializeTask(state:Session,plan:TaskPlan):Session {
 if(!plan.title || !Number.isFinite(plan.initialLow)||!Number.isFinite(plan.initialHigh)||plan.initialLow<=0||plan.initialHigh<plan.initialLow) return structuredClone(state);
 if(plan.kind==='arithmetic'&&(!Number.isInteger(plan.totalUnits)||plan.totalUnits!<1||plan.totalUnits!>1000||!Number.isInteger(plan.maxNumber)||plan.maxNumber!<2||plan.maxNumber!>100)) return structuredClone(state);
 const s=structuredClone(state);
 s.task=plan;s.title=plan.title;
 s.baseline=plan.historyBasis?{...plan.historyBasis.baseline}:{low:plan.initialLow,high:plan.initialHigh};s.personalized={low:plan.initialLow,high:plan.initialHigh};
 s.calibrationIds=plan.historyBasis?.sampleIds || [];
 s.topics=[{id:plan.kind==='arithmetic'?`arithmetic-${plan.maxNumber}-${plan.totalUnits}`:id(),title:plan.goal,source:'',status:'learning',seconds:s.seconds,base:(plan.initialLow+plan.initialHigh)/2,skipped:false,hints:0,evidenceIds:[]}];s.currentTopic=0;s.pendingCheck=null;
 s.estimateVersions=[{id:id(),at:Date.now(),usedSeconds:0,remaining:{...s.personalized},reason:plan.historyBasis?'已参考相关练习记录。':'大模型根据任务给出的初始估计，尚未使用本次个人表现；可以先摸底，也可以直接开始。',evidenceIds:[]}];
 if(plan.kind==='arithmetic')s.practice={completed:0,correct:0,firstCorrect:0,pending:[],mistakes:[],lastSeconds:0,measuredSeconds:0,records:[]};
 return s;
}
export function introduction(plan:TaskPlan, hasFoundation = false) {
 if(plan.historyBasis){
  const seconds=Math.round(plan.historyBasis.lastSeconds);
  const total=Math.round(plan.historyBasis.estimatedTotalSeconds ?? seconds);
  const historyText=plan.historyBasis.partialTiming ? `上次练习约 ${Math.floor(total/60)}分${total%60}秒（含未计时补估）。` : `上次练习用时 ${Math.floor(seconds/60)}分${seconds%60}秒。`;
  return `已参考你上次${plan.historyBasis.lastCount||plan.totalUnits}道${plan.historyBasis.lastMax||plan.maxNumber}以内的练习。${historyText}\n\n**本次预计 ${plan.initialLow}–${plan.initialHigh} 分钟。**\n\n可以直接开始，也可以先摸底；之后会根据本次表现调整。`;
 }
 return `已确定任务：${plan.title}。\n\n**大模型初估：${plan.initialLow}–${plan.initialHigh} 分钟有效时间。** 初估参考任务和你已说明的基础，尚无本次计时表现验证。\n\n${hasFoundation ? '你说明的基础已记录为自述，后续用实际表现验证。' : '你目前对这类内容是熟练、接触过，还是刚开始？可以简单说说，也可以跳过这个问题直接开始。'}\n\n${plan.kind==='arithmetic'?'可以说“先摸底”，做前5题；也可以说“直接开始”。两种方式都计入本次总题数，实际答题用时和正确情况会被记录。错题需要订正。':'可以先简单摸底，也可以直接开始；学习和检查结果会被记录。'}`;
}
function issue(s:Session) {
 const p=s.practice!,plan=s.task!;
 const remaining=plan.totalUnits!-p.completed;
 const count=Math.min(5,remaining||p.mistakes.length);
 p.pending=remaining?Array.from({length:count},()=>{
  const max=plan.maxNumber!;
  const a=Math.floor(Math.random()*(max+1));
  const operations=arithmeticOperations(plan);
  if(['multiply-divide','multiply','divide'].includes(operations)){
   const divisor=1+Math.floor(Math.random()*max);
   const quotient=1+Math.floor(Math.random()*Math.floor(max/divisor));
   const divide=operations==='divide'||(operations==='multiply-divide'&&Math.random()<.5);
   return {id:id(),expression:divide?`${divisor*quotient} ÷ ${divisor}`:`${divisor} × ${quotient}`,answer:divide?quotient:divisor*quotient,correction:false};
  }
  const add=operations==='add'||(operations==='add-subtract'&&Math.random()<.5);
  const b=Math.floor(Math.random()*((add?max-a:a)+1));
  return {id:id(),expression:`${a} ${add?'+':'−'} ${b}`,answer:add?a+b:a-b,correction:false};
 }):p.mistakes.slice(0,count).map(q=>({...q,correction:true}));
 p.lastSeconds=learningSeconds(s);
 const content=p.pending.map((q,i)=>`${i+1}. ${q.expression} = ?`).join('\n');
 message(s,'assistant',`${remaining?'开始这一组，计入本次总题数。':'先订正这一组错题。'}\n\n${content}\n\n请按顺序一次回复 ${count} 个答案，用空格或逗号分隔。需要休息可点暂停。回复后会显示反馈，再说“继续”进入下一组。`);
}
export function handlePracticeMessage(state:Session,text:string):Session|null {
 if(state.task?.kind!=='arithmetic'||!state.practice)return null;
 const repaired=repairPracticeMismatch(state);
 if(repaired!==state)return repaired;
 const s=structuredClone(state),p=s.practice!,value=text.trim();
 const input=()=>message(s,'user',value);
 if(/不是|作废|题.*不对|出错|重新出题/.test(value)){input();message(s,'assistant','当前题组仍以程序保存的题目为准，模型讲解不会更换待答题。'+(p.pending.length?'\n\n'+p.pending.map((q,i)=>`${i+1}. ${q.expression} = ?`).join('\n'):'请说“继续”生成题目。'));return s;}
 if(/练|做|换|改|出.*题|我想|我要/.test(value)&&/乘|除/.test(value)){
  const requested:Operations=/乘/.test(value)&&/除/.test(value)?'multiply-divide':/乘/.test(value)?'multiply':'divide';
  if(requested!==arithmeticOperations(s.task!)){input();message(s,'assistant','当前对话仍在进行原来的口算任务。要改练这种运算，请点击“新对话”并说明题数、范围和运算类型；原任务进度会保留，不会把它冒充为新题型。');return s;}
 }

 if(/^(暂停|休息|先停)/.test(value)){input();s.active=false;message(s,'assistant','已暂停计时，题目和进度会保留。准备好后可以继续作答。');return s;}
 if(/^(先摸底|摸底|开始摸底|直接开始|开始|继续|下一组)[！!。\s]*$/.test(value)){
  input();if(p.pending.length){message(s,'assistant','当前这组尚未提交，继续回答即可。');}
  else if(p.correct>=s.task!.totalUnits!){message(s,'assistant','本次练习已经完成。初始预测与实际耗时保留在画像与估时中。');}
  else issue(s);return s;
 }
 const answers=value.split(/[\s,，、;；]+/).filter(Boolean);
 if(!p.pending.length&&answers.length&&answers.every(a=>/^-?\d+$/.test(a))){input();message(s,'assistant','当前没有待答的程序题组，这些数字不会被判分。请说“继续”出题。');return s;}
 if(p.pending.length&&answers.every(a=>/^-?\d+$/.test(a))){
  const user=input();
  if(answers.length!==p.pending.length){message(s,'assistant',`当前需要 ${p.pending.length} 个答案，刚才收到 ${answers.length} 个。请按顺序重新提交，尚未计入成绩。`);return s;}
  const seconds=Math.max(0,learningSeconds(s)-p.lastSeconds);
  let correct=0;
  const feedback=p.pending.map((q,i)=>{
   const good=Number(answers[i])===q.answer;if(good)correct++;
   if(!q.correction){s.arithmeticStats=addStats(s.arithmeticStats||emptyStats(),questionStats(q.expression));p.completed++;if(good){p.correct++;p.firstCorrect++;}else p.mistakes.push(q);}
   else if(good){p.correct++;p.mistakes=p.mistakes.filter(m=>m.id!==q.id);}
   return `${good?'✓':'○'} ${q.expression} = ${q.answer}${good?'':`（你的答案：${answers[i]}）`}`;
  });
  p.records.push({messageId:user.id,count:p.pending.length,correct,seconds});p.measuredSeconds+=seconds;
  p.pending=[];
  const e={id:id(),sessionId:s.id,messageId:user.id,topicId:s.topics[0].id,kind:'mastery' as const,text:`本组 ${correct}/${answers.length} 正确；累计首次作答 ${p.completed}/${s.task!.totalUnits}，首次正确 ${p.firstCorrect} 题。仅记录具体表现，不推断整体能力。`,at:Date.now(),disputed:false,strength:'observed' as const};s.profile.evidence.push(e);s.topics[0].evidenceIds.push(e.id);
  const done=p.correct>=s.task!.totalUnits!;
  if(done){
   s.active=false;delete s.timerUpdatedAt;
   s.topics[0].status='verified';
   s.history.push({learnerId:s.learnerId||'development-default',difficulty:s.arithmeticStats,algorithmVersion:STUDY_TIMING_BASIS,id:id(),sessionId:s.id,topicId:s.topics[0].id,title:s.title,signature:arithmeticSignature(s.task!.totalUnits!,s.task!.maxNumber!,arithmeticOperations(s.task!)),timedAttempts:p.records.filter(r=>r.seconds>0).reduce((n,r)=>n+r.count,0),totalAttempts:p.records.reduce((n,r)=>n+r.count,0),seconds:learningSeconds(s),baseline:{...s.baseline},personalized:{...s.personalized},at:Date.now(),passed:true,disputed:false,timeValid:!p.timingAdjusted&&!s.studyTiming?.uncertain&&learningSeconds(s)>0,evidenceIds:[...s.topics[0].evidenceIds]});
  }
  message(s,'assistant',`${feedback.join('\n')}\n\n本组 ${correct}/${answers.length} 正确；首次作答进度 ${p.completed}/${s.task!.totalUnits}，待订正 ${p.mistakes.length} 题。${seconds>0?`本组有效作答 ${(seconds).toFixed(1)} 秒。`:'本组未记录有效用时。'}\n\n${done?'本次练习已完成。':'可以问我错题怎么做，或说“继续”进入下一组。'}`);return s;
 }
 return null;
}
