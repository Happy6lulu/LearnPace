"""Typed model-generated, auditable duration forecasts."""
from typing import Literal
from pydantic import Field, model_validator
from backend.agent_contracts import Contract

TIMING_BASIS='foreground-including-wait-v2'


class DurationProposal(Contract):
    goal:str=Field(min_length=1,max_length=500)
    domain:str=Field(min_length=1,max_length=100)
    topic:str=Field(min_length=1,max_length=100)
    kind:Literal['learning','arithmetic']='learning'
    difficulty:Literal['introductory','intermediate','advanced','unknown']='unknown'
    foundation:Literal['beginner','experienced','unknown']='unknown'
    totalUnits:int|None=Field(default=None,ge=1,le=1000)
    maxNumber:int|None=Field(default=None,ge=2,le=100)
    operations:Literal['add-subtract','multiply-divide','add','subtract','multiply','divide']|None=None
    initialLow:float=Field(gt=0,le=1440,allow_inf_nan=False)
    initialHigh:float=Field(gt=0,le=1440,allow_inf_nan=False)
    reason:str=Field(min_length=1,max_length=1000)

    @model_validator(mode='after')
    def ordered(self):
        if self.initialHigh<self.initialLow:raise ValueError('unordered duration')
        if self.kind=='arithmetic' and (self.totalUnits is None or self.maxNumber is None or self.operations is None):raise ValueError('missing arithmetic rules')
        return self


class DurationForecast(Contract):
    low:float=Field(gt=0,allow_inf_nan=False)
    high:float=Field(gt=0,allow_inf_nan=False)
    sampleCount:int=Field(ge=0)
    basis:Literal['personal-history','model-initial']
    timingBasis:Literal['foreground-including-wait-v2','foreground-nonwaiting-v1','arithmetic-answer-v1','unmeasured']
    reason:str
    uncertainty:str=''
    sampleIds:list[str]=Field(default_factory=list,max_length=30)
    algorithmVersion:str='time-quality-v1'
    task:DurationProposal


class DurationJudgment(Contract):
    low:float=Field(gt=0,le=1440,allow_inf_nan=False)
    high:float=Field(gt=0,le=1440,allow_inf_nan=False)
    reason:str=Field(min_length=1,max_length=1000)
    uncertainty:str=Field(min_length=1,max_length=1000)

    @model_validator(mode='after')
    def ordered(self):
        if self.high<self.low:raise ValueError('unordered duration')
        return self
