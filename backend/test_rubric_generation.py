"""Offline regressions for generated-rubric instructions and locked criteria."""
import json

import pytest

from backend.agent_contracts import Evaluation
from backend.agent_definitions import AGENTS, RUBRIC_GENERATION_RULES
from backend.app import PlanReply
from backend.test_eval_infrastructure import fixed_material, saved
from backend.test_learning_agents import setup
from backend.test_learning_workflow import FlowModel, run
from backend.test_mysql import engine, store


def test_generation_guidance_reaches_both_agents_without_changing_schema():
    for role in ('planner', 'teacher'):
        assert RUBRIC_GENERATION_RULES in AGENTS[role].prompt
    assert '必须复制已锁定标准' in AGENTS['teacher'].prompt
    assert '用“或”说明可接受的等价方向' in RUBRIC_GENERATION_RULES
    assert '必要的因果关系' in RUBRIC_GENERATION_RULES


@pytest.mark.parametrize('criteria', [
    ['解释共享计数的递增不是原子操作', '使用同步锁或 AtomicInteger 保证递增原子性'],
    ['说明两个线程使用不同监视器，因而不能互斥'],
])
def test_generated_criteria_are_locked_persisted_and_used_for_assessment(setup, criteria):
    class RubricModel(FlowModel):
        async def complete(self, messages, schema):
            result = await super().complete(messages, schema)
            if schema is PlanReply:
                result.curriculum.steps[0].criteria = criteria
            return result

    service, current = setup
    model = RubricModel()
    first = run(service, current, model)
    planner_messages = next(messages for messages, schema in model.calls if schema is PlanReply)
    assert RUBRIC_GENERATION_RULES in planner_messages[0]['content']
    assert model.teacher_calls[0].context['learningFlow']['step']['criteria'] == criteria
    assert saved(service, first.check.id)['criteria'] == criteria
    assert 'criteria' not in first.check.model_dump()

    result = run(service, current, model, '比较', first.check.model_dump())
    assessment_messages = next(messages for messages, schema in model.calls if schema is Evaluation)
    assert json.loads(assessment_messages[-1]['content'])['criteria'] == criteria
    assert result.assessment.status == 'passed'
