from pydantic import BaseModel, ConfigDict, Field, model_validator


class Record(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)


class Range(Record):
    low: float = Field(ge=0, allow_inf_nan=False)
    high: float = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def ordered(self):
        if self.high < self.low:
            raise ValueError("invalid range")
        return self


class Message(Record):
    id: str = Field(min_length=1)
    role: str = Field(pattern="^(user|assistant)$")
    text: str
    at: float = Field(ge=0, allow_inf_nan=False)


class Topic(Record):
    id: str = Field(min_length=1, max_length=200)
    title: str
    source: str
    status: str = Field(pattern="^(unknown|learning|prompted|verified|needs-verification)$")
    seconds: float = Field(ge=0, allow_inf_nan=False)
    base: float = Field(ge=0, allow_inf_nan=False)
    hints: float = Field(ge=0, allow_inf_nan=False)
    evidenceIds: list[str]


class Evidence(Record):
    id: str = Field(min_length=1, max_length=200)
    sessionId: str
    messageId: str
    topicId: str
    text: str
    disputed: bool
    kind: str = Field(pattern="^(mastery|misconception|preference|effectiveness|foundation)$")
    strength: str = Field(pattern="^(self-report|observed|verified)$")
    at: float = Field(ge=0, allow_inf_nan=False)


class Profile(Record):
    evidence: list[Evidence]


class Estimate(Record):
    at: float = Field(ge=0, allow_inf_nan=False)
    usedSeconds: float = Field(ge=0, allow_inf_nan=False)
    id: str = Field(min_length=1, max_length=200)
    reason: str
    remaining: Range
    evidenceIds: list[str]


class Completion(Record):
    sessionId: str
    topicId: str
    at: float = Field(ge=0, allow_inf_nan=False)
    passed: bool
    disputed: bool
    id: str = Field(min_length=1, max_length=200)
    title: str
    seconds: float = Field(ge=0, allow_inf_nan=False)
    baseline: Range
    personalized: Range
    evidenceIds: list[str]


class Correction(Record):
    at: float = Field(ge=0, allow_inf_nan=False)
    before: float = Field(ge=0, allow_inf_nan=False)
    after: float = Field(ge=0, allow_inf_nan=False)

class Session(Record):
    isSample: bool
    pendingCheck: dict | None

    schema_version: int = Field(alias="schema", ge=2, le=2)
    id: str = Field(min_length=1, max_length=64)
    createdAt: float = Field(ge=0, allow_inf_nan=False)
    title: str
    source: str
    active: bool
    seconds: float = Field(ge=0, allow_inf_nan=False)
    messages: list[Message]
    topics: list[Topic] = Field(min_length=1)
    currentTopic: int = Field(ge=0)
    profile: Profile
    history: list[Completion]
    baseline: Range
    personalized: Range
    estimateVersions: list[Estimate] = Field(min_length=1)
    calibrationIds: list[str]
    corrections: list[Correction]

    @model_validator(mode="after")
    def topic_exists(self):
        if self.currentTopic >= len(self.topics):
            raise ValueError("invalid current topic")
        for field in ('messages','topics','estimateVersions'):
            ids=[x.id for x in getattr(self,field)]
            if len(ids)!=len(set(ids)): raise ValueError('duplicate record')
        data=self.model_dump(by_alias=True)
        task=data.get('task')
        if task:
            if not all(isinstance(task.get(k),str) for k in ('title','goal','kind')) or task['kind'] not in ('arithmetic','learning'): raise ValueError('invalid task')
            if not all(isinstance(task.get(k),(int,float)) and task[k]>0 for k in ('initialLow','initialHigh')) or task['initialHigh']<task['initialLow']: raise ValueError('invalid task estimate')
            if task['kind']=='arithmetic' and (not isinstance(task.get('totalUnits'),int) or not 1<=task['totalUnits']<=1000 or not isinstance(task.get('maxNumber'),int) or not 2<=task['maxNumber']<=100): raise ValueError('invalid arithmetic task')
        github=data.get('github')
        if github:
            if not isinstance(github,dict) or not isinstance(github.get('repo'),str) or not isinstance(github.get('files'),list): raise ValueError('invalid github state')
            for f in github['files']:
                if not isinstance(f,dict) or not all(isinstance(f.get(k),str) for k in ('repo','path','url','content')) or not isinstance(f.get('truncated'),bool): raise ValueError('invalid source')

        p=data.get('practice')
        if p:
            for name in ('completed','correct','firstCorrect','lastSeconds','measuredSeconds'):
                if not isinstance(p.get(name),(int,float)) or p[name]<0: raise ValueError('invalid practice progress')
            for name in ('pending','mistakes'):
                if not isinstance(p.get(name),list): raise ValueError('invalid questions')
                for q in p[name]:
                    if not isinstance(q,dict) or not isinstance(q.get('id'),str) or not isinstance(q.get('expression'),str) or not isinstance(q.get('answer'),int) or not isinstance(q.get('correction'),bool): raise ValueError('invalid question')
            if not isinstance(p.get('records'),list): raise ValueError('invalid attempts')
            for r in p['records']:
                if not isinstance(r,dict) or not isinstance(r.get('messageId'),str) or any(not isinstance(r.get(k),(int,float)) or r[k]<0 for k in ('count','correct','seconds')): raise ValueError('invalid attempt')
        return self


class Notebook(Record):
    version: int = Field(ge=2, le=2)
    current: Session
    archive: list[Session]

    @model_validator(mode="after")
    def unique_sessions(self):
        ids = [self.current.id, *[s.id for s in self.archive]]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate conversation")
        return self


class SaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    operationId: str = Field(min_length=1, max_length=100)
    notebook: dict
    mode: str = Field(default="commit", pattern="^(commit|import)$")

    @model_validator(mode="after")
    def valid_notebook(self):
        Notebook.model_validate(self.notebook)
        return self
