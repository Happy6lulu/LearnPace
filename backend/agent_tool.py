"""One typed delegation protocol; task references bind to authoritative request data."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from fastapi import HTTPException


class TaskArguments(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)


class PlanningTask(TaskArguments):
    agent_type: Literal['planner']
    goal_message: Literal['latest_user']


class TeachingTask(TaskArguments):
    agent_type: Literal['teacher']
    request_message: Literal['latest_user']


class ForecastTask(TaskArguments):
    agent_type:Literal['forecaster']
    task_message:Literal['latest_user']


class AssessmentTask(TaskArguments):
    agent_type: Literal['assessor']
    check_id: Annotated[str, Field(min_length=1, max_length=64)]
    answer_message: Literal['latest_user']


class AgentInvocation(TaskArguments):
    task: Annotated[PlanningTask | TeachingTask | AssessmentTask | ForecastTask, Field(discriminator='agent_type')]


def validation_detail(error):
    errors = error.errors(include_input=False, include_url=False)
    if any(item['type'] in ('union_tag_invalid', 'union_tag_not_found') for item in errors):
        return 'task.agent_type必须为planner、teacher、assessor或forecaster。'
    missing = ['.'.join(map(str, item['loc'])) for item in errors if item['type'] == 'missing']
    if missing:
        return '缺少必要参数：' + '、'.join(missing[:3]) + '。'
    return '请按角色填写任务参数，消息引用必须为latest_user；不允许添加其他字段或改写答案。'


def invocation_for(role, body):
    """Deterministic routes use exactly the same contract as model delegation."""
    if role == 'planner':
        task = {'agent_type': role, 'goal_message': 'latest_user'}
    elif role == 'teacher':
        task = {'agent_type': role, 'request_message': 'latest_user'}
    elif role == 'forecaster':
        task={'agent_type':role,'task_message':'latest_user'}
    elif role == 'assessor':
        task = {'agent_type': role, 'check_id': (body.context.get('pendingCheck') or {}).get('id'),
                'answer_message': 'latest_user'}
    else:
        raise HTTPException(422, '未知的子Agent类型；可用类型为planner、teacher、assessor、forecaster。')
    return validate_invocation({'task': task}, body)


def validate_invocation(arguments, body, status_code=422):
    try:
        invocation = AgentInvocation.model_validate(arguments)
    except ValidationError as error:
        raise HTTPException(status_code,
            '子Agent任务参数无效：' + validation_detail(error)) from None
    if not body.messages or body.messages[-1].role != 'user':
        raise HTTPException(status_code, '子Agent任务需要以用户消息结尾，latest_user引用当前用户原始消息。')
    if isinstance(invocation.task, AssessmentTask):
        pending = body.context.get('pendingCheck') or {}
        if invocation.task.check_id != pending.get('id'):
            raise HTTPException(status_code, '评估只能使用当前待完成的已保存检查，不能指定其他检查。')
    return invocation


def parse_agent_call(calls, body):
    """Reject removed tools, malformed JSON and multi-delegation before any worker runs."""
    if len(calls) != 1 or calls[0]['function']['name'] != 'call_agent':
        raise HTTPException(502, '主Agent必须仅调用一次call_agent，不支持旧委派工具或批量委派。')
    try:
        arguments = AgentInvocation.model_validate_json(calls[0]['function']['arguments'])
    except ValidationError as error:
        raise HTTPException(502, '主Agent的call_agent参数无效：' + validation_detail(error)) from None
    except (ValueError, TypeError):
        raise HTTPException(502, '主Agent的call_agent参数无效，请按Agent类型填写任务参数后重试。') from None
    return validate_invocation(arguments, body, status_code=502)
