"""Business transitions for a bounded LangGraph loop across user turns."""
import asyncio
import hashlib
import re
import uuid
from fastapi import HTTPException
from backend.agent_tool import invocation_for
from backend.workflow_contracts import LearningFlow, LearningStep, Course
from backend.learning_records import timing_snapshot,accumulate,save_record

from backend.learning_intent import PAUSE
RESUME=re.compile(r'^\s*(?:(?:我回来了[，, ]*)?(?:继续|接着|恢复|开始)(?:(?:上次|之前|当前)的?)?(?:学习|学|内容|课程|进度|吧|了|。|！|!|\s)*|(?:我)?回来了)\s*$')


def source_hash(body):
    github=body.context.get('github')
    repo=github.get('repo','') if isinstance(github,dict) else ''
    return hashlib.sha256((body.source+'\0'+repo).encode()).hexdigest()


def course(curriculum):
    steps=[LearningStep(**step.model_dump(),id='lesson-'+uuid.uuid4().hex) for step in curriculum.steps]
    steps[0].status='active'
    return Course(curriculum=curriculum,steps=steps,current=0)


class LearningWorkflow:
    def __init__(self,store,sid,token,request_id,state,original):
        self.store,self.sid,self.token,self.request_id=store,sid,token,request_id
        self.state=state
        self.original=original
        self.prefix=[]
        self.assessment=None
        self.replay=False
        self.pausing=False
        self.initial_forecast=None
        self.recovered_answer=None

    async def checkpoint(self):
        self.state.lastRequest=self.request_id
        self.state=await asyncio.to_thread(self.store.save,self.sid,self.token,self.state)

    def prepare(self,body):
        if not self.state:return body
        flow=self.state
        step=flow.steps[flow.current]
        context={**body.context,'curriculum':flow.curriculum.model_dump(),
            'topic':{'id':step.id,'title':step.title,'status':'verified' if step.status=='passed' else 'learning'},
            'pendingCheck':flow.pendingCheck.model_dump() if flow.pendingCheck else None}
        if not context.get('task') and flow.taskPlan:context['task']=flow.taskPlan
        if flow.durationForecast:context['durationForecast']=flow.durationForecast.model_dump()
        # Recompute the existing immutable-check fingerprint for the actual lesson/task.
        from backend.teaching_graph import compact_body
        prepared=compact_body(self.original.model_copy(update={'context':context}),self.store.agents)
        feedback=flow.lastAssessment
        prepared.context['learningFlow']={'phase':flow.phase,'goal':flow.curriculum.goal,
            'step':step.model_dump(exclude={'attempts','id'}),'isPrerequisiteCourse':bool(flow.returnTo),
            'completedSteps':[item.title for item in flow.steps if item.status=='passed'],
            'feedback':{'status':feedback.status,'feedback':feedback.feedback,'criticalError':feedback.criticalError,
                'unmet':[item.reason for item in feedback.items if not item.met],
                'prerequisiteGap':feedback.prerequisiteGap.model_dump() if feedback.prerequisiteGap else None} if feedback else None}
        return prepared

    async def select(self,body,hint,skip):
        """Return a role, or None for the existing initial-task router."""
        if not self.state:return None
        flow=self.state
        text=body.messages[-1].content
        if re.search(r'^\s*(?:(?:我想|我要|现在|请帮我)?(?:改学|换学|改练|换练)|(?:把)?(?:目标|任务)(?:改成|换成)|换个(?:学习)?目标)',text):
            raise HTTPException(409,'切换目标请新建学习任务；原任务进度和耗时已保留，不会混入新任务。')
        if source_hash(self.original)!=flow.sourceHash:
            raise HTTPException(409,'资料或仓库已改变，请新建学习任务，避免沿用旧的检查和学习进度。')
        incoming_task=self.original.context.get('task') or {}
        # Full client plans are immutable within a session. Minimal legacy context
        # is not treated as an authoritative replacement plan.
        if flow.taskPlan and 'initialLow' in incoming_task and any(
                incoming_task.get(field)!=flow.taskPlan.get(field)
                for field in ('kind','goal','totalUnits','maxNumber','operations')):
            raise HTTPException(409,'学习目标或任务规模已改变，请新建学习任务；原进度和耗时将保留。')
        incoming=(self.original.context.get('pendingCheck') or {}).get('id')
        if flow.lastAssessment and incoming==flow.lastAssessment.checkId:
            self.assessment=flow.lastAssessment
        if PAUSE.search(text):
            self.pausing=True
            return 'teacher'
        if flow.phase=='paused':
            flow.phase=flow.resumePhase or 'teaching'
            flow.resumePhase=None
            await self.checkpoint()
        # Explicit resume after an interrupted submission uses the answer already
        # stored with this exact check, rather than grading the word “继续”.
        if flow.phase=='awaiting-answer' and RESUME.fullmatch(text) and incoming in (None,flow.pendingCheck.id):
            prepared=self.prepare(body)
            answer=await asyncio.to_thread(self.store.agents.submitted_answer,flow.pendingCheck.id,
                self.sid,flow.steps[flow.current].id,prepared.context['sourceHash'])
            if answer is not None:
                self.recovered_answer=answer
                return 'assessor'
        # Retry after a lost final response: reproduce the saved lesson/check, never grade again.
        if flow.phase=='awaiting-answer' and (RESUME.fullmatch(text) or not incoming or
                (flow.lastRequest==self.request_id and incoming!=flow.pendingCheck.id)):
            self.replay=True
            return 'teacher'
        if flow.phase=='awaiting-answer':
            if incoming!=flow.pendingCheck.id:raise HTTPException(409,'题目已更新，请刷新当前学习步骤后作答。')
            if hint.search(text) or skip.search(text):
                if hint.search(text):flow.assisted=True
                check=await asyncio.to_thread(self.store.agents.touch_check,flow.pendingCheck.id,
                    self.sid,flow.steps[flow.current].id,self.prepare(body).context['sourceHash'],bool(skip.search(text)))
                if skip.search(text):
                    flow.steps[flow.current].status='skipped'
                    flow.pendingCheck=None
                    self.next_step()
                    self.prefix.append('已跳过本次检查；跳过的步骤仍未独立验证。')
                else:
                    from backend.agent_contracts import PublicCheck
                    flow.pendingCheck=PublicCheck.model_validate(check)
                    flow.phase='remediation'
                await self.checkpoint()
                return 'teacher'
            return 'assessor'
        if flow.phase=='replanning':return 'planner'
        return 'teacher'

    def next_step(self):
        flow=self.state
        if flow.current+1<len(flow.steps):
            flow.current+=1
            flow.steps[flow.current].status='active'
            flow.phase='teaching'
        elif flow.returnTo:
            previous=flow.returnTo
            flow.curriculum,flow.steps,flow.current=previous.curriculum,previous.steps,previous.current
            flow.returnTo=None
            flow.phase='teaching'
            self.prefix.append('前置补学流程已完成，现在回到原知识点；仍需要新的独立检查。')
        else:
            flow.phase='completed'

    async def after(self,body,result,role):
        """Each transition checkpoints before another model call; never synthesizes a user answer."""
        if role=='planner':
            new=course(result.curriculum)
            if self.state and self.state.phase=='replanning':
                flow=self.state
                flow.curriculum,flow.steps,flow.current=new.curriculum,new.steps,new.current
                flow.phase='teaching'
            else:
                self.state=LearningFlow(**new.model_dump(),sourceHash=source_hash(self.original),
                    taskPlan=result.plan.model_dump() if result.plan else None,
                    durationForecast=self.initial_forecast,timingStart=timing_snapshot(self.original))
                self.state.timingScopeComplete=not self.original.context.get('task') or timing_snapshot(self.original)['elapsed']==0
            self.prefix.append(result.reply)
            await self.checkpoint()
            return 'teacher'
        if not self.state:return None
        flow=self.state
        if role=='assessor':
            assessment=result.assessment
            self.assessment=assessment
            flow.lastAssessment=assessment
            flow.pendingCheck=None
            step=flow.steps[flow.current]
            graded_step=step.model_copy(deep=True)
            snapshot,total=accumulate(flow,self.original)
            step.attempts+=1
            if assessment.status=='passed' and assessment.coverage==1 and not assessment.criticalError:
                step.status='passed'
                self.next_step()
            else:
                flow.phase='remediation'
                gap=assessment.prerequisiteGap
                if gap and flow.returnTo is None and flow.replans<2:
                    flow.returnTo=Course(curriculum=flow.curriculum,steps=flow.steps,current=flow.current).model_copy(deep=True)
                    flow.phase='replanning'
                    flow.replans+=1
            await asyncio.to_thread(save_record,self.store.agents,self.sid,assessment.checkId,flow,graded_step,assessment,snapshot,total)
            await self.checkpoint()
            if flow.phase=='completed':return None
            self.prefix.append(result.reply)
            return 'planner' if flow.phase=='replanning' else 'teacher'
        if self.pausing:
            if flow.phase!='paused':flow.resumePhase=flow.phase
            flow.phase='paused'
            # The original outstanding question is retained, never marked skipped.
        elif not self.replay and flow.phase!='completed':
            if result.check:
                flow.pendingCheck=result.check
                flow.phase='awaiting-answer'
            else:
                flow.pendingCheck=None
                flow.phase='teaching'
        await self.checkpoint()
        return None

    async def finalize(self,result):
        if not self.state:return result
        flow=self.state
        combined='\n\n'.join([*(text[:3000] for text in self.prefix),result.reply])[:12000]
        if flow.phase=='completed':
            passed=sum(step.status=='passed' for step in flow.steps)
            combined+='\n\n'+('本计划的全部步骤已按各自完成标准独立验证。' if passed==len(flow.steps)
                else f'本轮学习流程结束，{passed}/{len(flow.steps)}个步骤独立验证，其余仍待验证。')
        if flow.pendingCheck and flow.phase!='paused' and flow.pendingCheck.question not in combined:
            combined=combined[:10000]+'\n\n**独立检查**\n'+flow.pendingCheck.question
        data=result.model_dump() | {'reply':combined[:12000], 'learningFlow':flow.model_dump(),
            'curriculum':flow.curriculum.model_dump()}
        if self.assessment:data['assessment']=self.assessment.model_dump()
        if not self.original.context.get('task') and flow.taskPlan:data['plan']=flow.taskPlan
        if flow.phase!='paused':flow.lastReply=data['reply']
        await self.checkpoint()
        data['learningFlow']=self.state.model_dump()
        return type(result).model_validate(data)
