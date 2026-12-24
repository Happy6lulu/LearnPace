"""Unified delegation contracts and permission boundaries, without paid model calls."""
import asyncio
import json

import pytest
import httpx
import sqlalchemy as sa
from fastapi import HTTPException
from pydantic import ValidationError, SecretStr

from backend.agent_definitions import AGENTS, AGENT_TOOL, COMMANDER_PROMPT, tools_for
from backend.agent_tool import AgentInvocation, invocation_for, parse_agent_call, validate_invocation
from backend.app import ChatReply, PlanReply, DeepSeek, Settings
from backend.db import schema as t
from backend.learning_agents import LearningAgents
from backend.teaching_graph import compact_body
from backend.test_learning_agents import Model, request, setup
from backend.test_mysql import engine, store


def call(arguments, name='call_agent'):
    return {'function': {'name': name, 'arguments': json.dumps(arguments)}}


def body():
    return request({'id': 'session', 'source': '原文'}, '本轮用户原话')


def test_catalog_schema_prompts_and_permissions_share_role_definitions():
    assert AGENT_TOOL['function']['name'] == 'call_agent'
    schema = AGENT_TOOL['function']['parameters']
    assert schema['properties']['task']['discriminator']['propertyName'] == 'agent_type'
    assert schema['additionalProperties'] is False
    for role, definition in AGENTS.items():
        assert role in COMMANDER_PROMPT and definition.requirements in COMMANDER_PROMPT
        assert definition.prompt and definition.model_role == role
        assert f'"{role}"' in json.dumps(schema)
    assert tools_for('planner') == tools_for('assessor') == []
    assert {tool['function']['name'] for tool in tools_for('teacher')} == {'github_search', 'github_list', 'github_read'}
    assert all('delegate_' not in prompt for prompt in (COMMANDER_PROMPT, AGENT_TOOL['function']['description']))


@pytest.mark.parametrize('arguments', [
    {}, {'task': {'agent_type': 'unknown'}},
    {'task': {'agent_type': 'planner'}},
    {'task': {'agent_type': 'teacher', 'goal_message': 'latest_user'}},
    {'task': {'agent_type': 'planner', 'goal_message': 'rewritten goal'}},
    {'task': {'agent_type': 'assessor', 'answer_message': 'latest_user'}},
    {'task': {'agent_type': 'assessor', 'check_id': '', 'answer_message': 'latest_user'}},
    {'task': {'agent_type': 'assessor', 'check_id': 'check', 'answer_message': 'latest_user', 'answer': '伪造答案'}},
    {'task': {'agent_type': 'teacher', 'request_message': 'latest_user', 'tools': ['call_agent']}},
])
def test_invalid_agent_and_role_specific_arguments_are_understandable_errors(arguments):
    with pytest.raises(HTTPException) as error:
        validate_invocation(arguments, body())
    assert error.value.status_code == 422 and '子Agent任务参数无效' in error.value.detail


def test_removed_tools_multiple_calls_malformed_json_and_wrong_check_fail_closed():
    valid = {'task': {'agent_type': 'planner', 'goal_message': 'latest_user'}}
    for calls in ([call({}, 'delegate_planner')], [call(valid), call(valid)],
                  [{'function': {'name': 'call_agent', 'arguments': '{broken'}}]):
        with pytest.raises(HTTPException) as error:
            parse_agent_call(calls, body())
        assert error.value.status_code == 502
    assessment = {'task': {'agent_type': 'assessor', 'check_id': 'foreign', 'answer_message': 'latest_user'}}
    with pytest.raises(HTTPException, match='当前待完成'):
        validate_invocation(assessment, body())
    invocation = invocation_for('teacher', body())
    with pytest.raises(ValidationError):
        invocation.task.agent_type = 'planner'


def test_all_roles_use_one_executor_and_persist_typed_tasks(setup, monkeypatch):
    service, current = setup
    model = Model()
    calls = []
    original = LearningAgents.call_agent
    async def spy(self, prepared, invocation):
        calls.append(invocation.task.model_dump())
        return await original(self, prepared, invocation)
    monkeypatch.setattr(LearningAgents, 'call_agent', spy)
    async def run(prepared):
        async def teacher(prepared):
            result=await model.complete([], ChatReply)
            if prepared.context.get('learningFlow'):result.checkDraft.criteria=prepared.context['learningFlow']['step']['criteria']
            return result
        return await LearningAgents(model, service, teacher, ChatReply, PlanReply).run(prepared)
    assert asyncio.run(run(request(current, '重新制定学习计划'))).agentRole == 'teacher'
    first = asyncio.run(run(request(current)))
    assert first.agentRole == 'teacher'
    answer = request(current, '需要比较条件', first.check.model_dump())
    assert asyncio.run(run(answer)).assessment.status == 'passed'
    assert [task['agent_type'] for task in calls] == ['forecaster', 'planner', 'teacher', 'teacher', 'assessor']
    assert calls[-1]['check_id'] == first.check.id and calls[-1]['answer_message'] == 'latest_user'
    runs = service.runs(current['id'])
    for row in runs:
        if row['role'] != 'main':
            assert row['parentId'] and row['promptVersion'] == 'learning-memory-v5'
    with service.engine.connect() as db:
        inputs = db.execute(sa.select(t.agent_runs.c.role, t.agent_runs.c.input).where(
            t.agent_runs.c.learner_id == service.learner,
            t.agent_runs.c.conversation_id == current['id'], t.agent_runs.c.role != 'main')).all()
    assert {payload['task']['agent_type'] for role, payload in inputs} == {'forecaster', 'planner', 'teacher', 'assessor'}
    assert all(payload['task']['agent_type'] == role for role, payload in inputs)


def test_direct_assessor_invocation_cannot_change_checks_answers_or_skip_policy(setup):
    service, current = setup
    model = Model()
    async def teacher(_):
        return await model.complete([], ChatReply)
    async def run():
        agents = LearningAgents(model, service, teacher, ChatReply, PlanReply)
        first = await agents.run(request(current))
        prepared = compact_body(request(current, '给个提示', first.check.model_dump()))
        invocation = invocation_for('assessor', prepared)
        with pytest.raises(HTTPException, match='提示、跳过'):
            await agents.call_agent(prepared, invocation)
        prepared = compact_body(request(current, '比较', first.check.model_dump()))
        without_store = LearningAgents(model, None, teacher, ChatReply, PlanReply)
        with pytest.raises(HTTPException) as error:
            await without_store.call_agent(prepared, invocation)
        assert error.value.status_code == 503
    asyncio.run(run())


@pytest.mark.parametrize('name,arguments', [
    ('delegate_teacher', {}),
    ('call_agent', {'task': {'agent_type': 'unknown'}}),
    ('call_agent', {'task': {'agent_type': 'planner'}}),
    ('call_agent', {'task': {'agent_type': 'assessor', 'check_id': 'fake', 'answer_message': 'latest_user'}}),
])
def test_bad_commander_calls_fail_before_child_start_and_are_logged(setup, name, arguments):
    service, current = setup
    def handler(request):
        data = json.loads(request.content)
        assert [tool['function']['name'] for tool in data['tools']] == ['call_agent']
        return httpx.Response(200, json={'choices': [{'finish_reason': 'tool_calls', 'message': {
            'content': None, 'tool_calls': [{'id': 'call_1', 'type': 'function',
                'function': {'name': name, 'arguments': json.dumps(arguments)}}]}}]})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            model = DeepSeek(Settings(SecretStr('fake')), client)
            async def teacher(_):
                pytest.fail('invalid delegation must not execute a worker')
            agents = LearningAgents(model, service, teacher, ChatReply, PlanReply)
            with pytest.raises(HTTPException) as error:
                await agents.run(request(current, '不知道接下来学什么'))
            assert error.value.status_code == 502
    asyncio.run(run())
    rows = service.runs(current['id'])
    assert len(rows) == 1 and rows[0]['role'] == 'main' and rows[0]['status'] == 'failed'
