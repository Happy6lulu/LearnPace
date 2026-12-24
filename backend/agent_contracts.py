"""Versioned contracts shared by isolated learning-agent roles."""
from typing import Literal,Annotated
from pydantic import BaseModel,ConfigDict,Field

class Contract(BaseModel):
    model_config=ConfigDict(extra='forbid')

class Step(Contract):
    title:Annotated[str,Field(min_length=1,max_length=100)]
    goal:Annotated[str,Field(min_length=1,max_length=500)]
    prerequisites:list[Annotated[str,Field(min_length=1,max_length=100)]]=Field(default_factory=list,max_length=8)
    criteria:list[Annotated[str,Field(min_length=1,max_length=400)]]=Field(min_length=1,max_length=8)

class Curriculum(Contract):
    goal:Annotated[str,Field(min_length=1,max_length=500)]
    steps:list[Step]=Field(min_length=1,max_length=8)

class CheckDraft(Contract):
    question:Annotated[str,Field(min_length=1,max_length=1500)]
    criteria:list[Annotated[str,Field(min_length=1,max_length=400)]]=Field(min_length=1,max_length=8)
    sourceQuote:Annotated[str,Field(max_length=3000)]=''

class PublicCheck(Contract):
    id:str
    topicId:str
    question:str
    hinted:bool=False

class CriterionJudgment(Contract):
    index:int=Field(ge=0,le=7,strict=True)
    met:bool=Field(strict=True)
    quote:Annotated[str,Field(max_length=1500)]=''
    reason:Annotated[str,Field(min_length=1,max_length=500)]

class PrerequisiteGap(Contract):
    prerequisite:Annotated[str,Field(min_length=1,max_length=100)]
    quote:Annotated[str,Field(min_length=1,max_length=1500)]
    reason:Annotated[str,Field(min_length=1,max_length=500)]

class Evaluation(Contract):
    items:list[CriterionJudgment]=Field(min_length=1,max_length=8)
    criticalError:bool=Field(strict=True)
    feedback:Annotated[str,Field(min_length=1,max_length=2000)]
    prerequisiteGap:PrerequisiteGap|None=None

class Assessment(Evaluation):
    checkId:str
    topicId:str
    status:Literal['passed','needs-review','prompted']
    coverage:float=Field(ge=0,le=1)
    basis:Literal['source','model-generated']
