"""Durable, user-paced learning state, independent of transient graph objects."""
from typing import Literal
from pydantic import Field, model_validator
from backend.agent_contracts import Contract, Curriculum, Step, PublicCheck, Assessment
from backend.duration_contracts import DurationForecast

Phase = Literal['teaching','awaiting-answer','remediation','replanning','paused','completed']


class LearningStep(Step):
    id:str=Field(min_length=1,max_length=64)
    status:Literal['pending','active','passed','skipped']='pending'
    attempts:int=Field(default=0,ge=0)


class Course(Contract):
    curriculum:Curriculum
    steps:list[LearningStep]=Field(min_length=1,max_length=8)
    current:int=Field(default=0,ge=0)

    @model_validator(mode='after')
    def valid_current(self):
        if self.current>=len(self.steps):raise ValueError('invalid current step')
        if len({step.id for step in self.steps})!=len(self.steps):raise ValueError('duplicate lesson id')
        if len(self.steps)!=len(self.curriculum.steps):raise ValueError('course steps mismatch')
        return self


class LearningFlow(Course):
    version:Literal[1]=1
    revision:int=Field(default=0,ge=0)
    phase:Phase='teaching'
    resumePhase:Phase|None=None
    sourceHash:str
    pendingCheck:PublicCheck|None=None
    lastAssessment:Assessment|None=None
    lastReply:str=''
    taskPlan:dict|None=None
    returnTo:Course|None=None
    replans:int=Field(default=0,ge=0,le=2)
    lastRequest:str=''
    durationForecast:DurationForecast|None=None
    timingStart:dict|None=None
    timingTotals:dict=Field(default_factory=dict)
    timingScopeComplete:bool=False
    assisted:bool=False

    @model_validator(mode='after')
    def valid_checkpoint(self):
        if self.phase=='awaiting-answer' and not self.pendingCheck:raise ValueError('missing pending question')
        if self.pendingCheck and self.pendingCheck.topicId!=self.steps[self.current].id:raise ValueError('question belongs to another lesson')
        if self.phase=='completed' and self.pendingCheck:raise ValueError('completed course cannot await an answer')
        return self


def project_flow(session, flow):
    """Overlay authoritative progress without deleting old topics, time or messages."""
    session['learningFlow']=flow.model_dump()
    session['curriculum']=flow.curriculum.model_dump()
    all_steps=[*(flow.returnTo.steps if flow.returnTo else []),*flow.steps]
    for step in all_steps:
        topic=next((topic for topic in session['topics'] if topic['id']==step.id),None)
        if topic is None:
            topic={'id':step.id,'source':'','seconds':0,'base':0,'hints':0,'evidenceIds':[]}
            session['topics'].append(topic)
        topic.update(title=step.title,status='verified' if step.status=='passed' else 'learning' if step.status=='active' else 'unknown',skipped=step.status=='skipped')
    session['currentTopic']=next(i for i,topic in enumerate(session['topics']) if topic['id']==flow.steps[flow.current].id)
    session['pendingCheck']=flow.pendingCheck.model_dump() | {'variant':0} if flow.pendingCheck else None
    return session
