export const STUDY_TIMING_BASIS='foreground-including-wait-v2' as const;
export type StudyTiming = {basis:typeof STUDY_TIMING_BASIS|'foreground-nonwaiting-v1';effectiveSeconds:number;waitingSeconds:number;hiddenSeconds:number;unclassifiedSeconds:number;waiting:boolean;hidden:boolean;uncertain?:boolean};
export const initialStudyTiming=(unclassifiedSeconds=0):StudyTiming=>({basis:STUDY_TIMING_BASIS,effectiveSeconds:0,waitingSeconds:0,hiddenSeconds:0,unclassifiedSeconds,waiting:false,hidden:false,...(unclassifiedSeconds>0?{uncertain:true}:{})});
export const learningSeconds=(session:{studyTiming?:StudyTiming}):number=>session.studyTiming?.basis===STUDY_TIMING_BASIS?session.studyTiming.effectiveSeconds:0;
export function currentStudyTiming(value:StudyTiming|undefined,priorSeconds:number):StudyTiming {
 if(value?.basis===STUDY_TIMING_BASIS)return {...value};
 // Legacy waiting and hidden periods overlap; their foreground share cannot be reconstructed.
 return {...initialStudyTiming(priorSeconds),waiting:value?.waiting||false,hidden:value?.hidden||false};
}
export function allocateStudyTime(value:StudyTiming|undefined,delta:number,priorSeconds:number):StudyTiming {
 const timing=currentStudyTiming(value,priorSeconds);
 if(timing.hidden)timing.hiddenSeconds+=delta;
 else {
  timing.effectiveSeconds+=delta;
  // Diagnostic subset of foreground learning, never subtracted or added twice.
  if(timing.waiting)timing.waitingSeconds+=delta;
 }
 return timing;
}
