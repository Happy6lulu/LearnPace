import type {Assessment,AgentCheck,Curriculum,Session,DurationForecast} from './conversation';
export type FlowStep=Curriculum['steps'][number]&{id:string;status:'pending'|'active'|'passed'|'skipped';attempts:number};
export type FlowCourse={curriculum:Curriculum;steps:FlowStep[];current:number};
export type LearningFlow=FlowCourse&{version:1;durationForecast?:DurationForecast|null;revision:number;phase:'teaching'|'awaiting-answer'|'remediation'|'replanning'|'paused'|'completed';resumePhase?:string|null;sourceHash:string;pendingCheck:AgentCheck|null;lastAssessment:Assessment|null;lastReply:string;taskPlan:Record<string,unknown>|null;returnTo:FlowCourse|null;replans:number;lastRequest:string};

export function validFlow(flow:LearningFlow|undefined|null,previous?:LearningFlow):flow is LearningFlow {
 return !!flow&&flow.version===1&&Number.isInteger(flow.revision)&&flow.revision>=(previous?.revision??0)
  &&['teaching','awaiting-answer','remediation','replanning','paused','completed'].includes(flow.phase)
  &&Array.isArray(flow.steps)&&flow.steps.length>0&&flow.current>=0&&flow.current<flow.steps.length
  &&flow.steps.every(s=>typeof s.id==='string'&&typeof s.title==='string'&&Array.isArray(s.criteria)&&['pending','active','passed','skipped'].includes(s.status));
}

export function applyLearningFlow(session:Session,flow:LearningFlow){
 if(flow.durationForecast)session.durationForecast=structuredClone(flow.durationForecast);
 session.learningFlow=structuredClone(flow);session.curriculum=structuredClone(flow.curriculum);
 for(const step of [...(flow.returnTo?.steps||[]),...flow.steps]){
  let topic=session.topics.find(t=>t.id===step.id);
  if(!topic){topic={id:step.id,title:step.title,source:'',status:'unknown',seconds:0,base:0,hints:0,skipped:false,evidenceIds:[]};session.topics.push(topic);}
  topic.title=step.title;topic.status=step.status==='passed'?'verified':step.status==='active'?'learning':'unknown';topic.skipped=step.status==='skipped';
 }
 session.currentTopic=session.topics.findIndex(t=>t.id===flow.steps[flow.current].id);
 session.pendingCheck=flow.pendingCheck?{...flow.pendingCheck,variant:0}:null;
 if(flow.phase==='completed'||flow.phase==='paused'){session.active=false;delete session.timerUpdatedAt;}
}
