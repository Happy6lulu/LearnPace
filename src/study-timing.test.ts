import {describe,it,expect} from 'vitest';
import {createSession,setActive,setStudyMode,syncTimer,correctTime} from './conversation';
import {restorePausedNotebook} from './storage';
import {businessFingerprint} from './archive-sync';
import {learningSeconds,STUDY_TIMING_BASIS} from './study-timing';
describe('separate foreground study and system waiting',()=>{
 it('includes foreground model waiting and excludes hidden time from the displayed learning clock',()=>{
  let s=setActive(createSession({source:'',now:0}),true,0);
  s=setStudyMode(s,{waiting:true},10000);
  s=setStudyMode(s,{waiting:false},30000);
  s=setStudyMode(s,{hidden:true},40000);
  s=setStudyMode(s,{hidden:false},70000);
  s=setActive(s,false,80000);
  expect(s.seconds).toBe(80);
  expect(s.studyTiming).toMatchObject({basis:STUDY_TIMING_BASIS,effectiveSeconds:50,waitingSeconds:20,hiddenSeconds:30,unclassifiedSeconds:0});
  expect(learningSeconds(s)).toBe(50);
  expect(syncTimer(s,100000).seconds).toBe(80);
 });
 it('does not count overlapping hidden and waiting periods twice',()=>{
  let s=setActive(createSession({source:'',now:0}),true,0);
  s=setStudyMode(s,{waiting:true,hidden:true},0);s=syncTimer(s,10000);
  expect(s.studyTiming?.waitingSeconds).toBe(0);expect(s.studyTiming?.hiddenSeconds).toBe(10);
  expect(learningSeconds(s)).toBe(0);
 });
 it('keeps legacy time unclassified and restores checkpoints paused',()=>{
  let s=createSession({source:'',now:0});delete s.studyTiming;s.seconds=30;
  s=setActive(s,true,0);s=syncTimer(s,10000);
  expect(s.studyTiming).toMatchObject({unclassifiedSeconds:30,effectiveSeconds:10});
  const restored=restorePausedNotebook(JSON.stringify({version:2,current:setStudyMode(s,{waiting:true},10000),archive:[]}))!.current;
  expect(restored.active).toBe(false);expect(restored.studyTiming?.waiting).toBe(false);
  expect(restored.studyTiming?.uncertain).toBe(true);
  expect(syncTimer(restored,999999).seconds).toBe(40);
 });
 it('counter ticks use checkpoints and corrections preserve raw classified counters',()=>{
  const s=setActive(createSession({source:'',now:0}),true,0);
  const later=syncTimer(s,10000);
  expect(businessFingerprint({version:2,current:s,archive:[]})).toBe(businessFingerprint({version:2,current:later,archive:[]}));
  const corrected=correctTime(later,5,10000);
  expect(corrected.studyTiming?.effectiveSeconds).toBe(10);expect(corrected.studyTiming?.uncertain).toBe(true);
 });
 it('resumes a reliably paused checkpoint without including time away',()=>{
  let s=setActive(createSession({source:'',now:0}),true,0);
  s=setActive(s,false,10000);
  const restored=restorePausedNotebook(JSON.stringify({version:2,current:s,archive:[]}))!.current;
  expect(restored.studyTiming?.uncertain).not.toBe(true);
  const resumed=setActive(restored,true,1000000);
  const finished=setActive(resumed,false,1020000);
  expect(finished.seconds).toBe(30);
  expect(finished.studyTiming?.effectiveSeconds).toBe(30);
 });
});

it('matches the displayed clock across waiting, background, pause and resume',()=>{
 let s=setActive(createSession({source:'',now:0}),true,0);
 s=setStudyMode(s,{waiting:true},10000); // foreground study 10
 s=syncTimer(s,15000);expect(learningSeconds(s)).toBe(15);
 s=setStudyMode(s,{hidden:true},15000);
 s=setStudyMode(s,{waiting:false},20000);expect(learningSeconds(s)).toBe(15);
 s=setStudyMode(s,{hidden:false},30000);
 s=setActive(s,false,40000);expect(learningSeconds(s)).toBe(25);
 s=syncTimer(s,60000);expect(learningSeconds(s)).toBe(25);
 s=setActive(s,true,60000);s=setActive(s,false,70000);
 expect(learningSeconds(s)).toBe(35);expect(s.seconds).toBe(50);
 expect(s.studyTiming?.waitingSeconds).toBe(5);expect(s.studyTiming?.hiddenSeconds).toBe(15);
});

it('keeps legacy overlap unclassified instead of fabricating foreground waiting',()=>{
 let s=createSession({source:'',now:0});s.seconds=30;
 s.studyTiming={basis:'foreground-nonwaiting-v1',effectiveSeconds:10,waitingSeconds:20,
  hiddenSeconds:0,unclassifiedSeconds:0,waiting:false,hidden:false};
 expect(learningSeconds(s)).toBe(0);
 s=setActive(s,true,100000);s=syncTimer(s,110000);
 expect(s.studyTiming).toMatchObject({basis:STUDY_TIMING_BASIS,effectiveSeconds:10,unclassifiedSeconds:30,uncertain:true});
 expect(s.seconds).toBe(40);
});

it('rejects corrupted study counters instead of silently treating them as valid time',()=>{
 const s=createSession({source:'',now:0});
 s.studyTiming!.effectiveSeconds=-1;
 expect(restorePausedNotebook(JSON.stringify({version:2,current:s,archive:[]}))).toBeNull();
});
