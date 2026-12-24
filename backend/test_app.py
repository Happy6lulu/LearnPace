import json

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from backend.app import Settings, create_app

PAYLOAD = {"source": "有效学习时间包含阅读与思考，不包含暂停和模型等待。", "context": {}, "messages": [{"role": "user", "content": "带我学"}]}
SETTINGS = Settings(SecretStr("fake-unit-test-key"))


def model_response(output, finish="stop"):
    return httpx.Response(200, json={"choices": [{"finish_reason": finish, "message": {"content": json.dumps(output, ensure_ascii=False)}}]})


def client_for(handler, settings=SETTINGS):
    return TestClient(create_app(settings, httpx.MockTransport(handler)))


def test_health_status_and_documented_contract():
    with client_for(lambda _: model_response({"reply": "你好"})) as client:
        assert client.get("/api/health").json()["service"] == "time-agent-fastapi"
        assert client.get("/api/status").json() == {"configured": True}
        assert "fake-unit-test-key" not in client.get("/api/status").text
        paths = client.get("/openapi.json").json()["paths"]
        assert {"/api/chat", "/api/summarize", "/api/status"} <= paths.keys()
        assert client.get("/docs").status_code == 200


def test_chat_contract_and_upstream_authorization():
    def handler(request):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        assert request.headers["authorization"] == "Bearer fake-unit-test-key"
        body = json.loads(request.content)
        assert body["messages"][-1] == PAYLOAD["messages"][0]
        assert PAYLOAD["source"] in body["messages"][0]["content"]
        return model_response({"reply": "先理解什么时间计入学习。", "observation": None})
    with client_for(handler) as client:
        result = client.post("/api/chat", json=PAYLOAD)
        assert result.status_code == 200
        assert result.json()["reply"] == "先理解什么时间计入学习。"


def test_summary_contract():
    with client_for(lambda _: model_response({"title": "学习计时", "summary": "区分有效时间与等待。"})) as client:
        assert client.post("/api/summarize", json={"source": PAYLOAD["source"]}).json() == {"title": "学习计时", "summary": "区分有效时间与等待。"}


def test_sql_reply_format_is_constrained_before_first_request():
    calls=[]
    def handler(request):
        body=json.loads(request.content);calls.append(body)
        assert 'JSON 转义' in body['messages'][0]['content']
        return model_response({'reply':'SELECT * FROM users;\nUPDATE users SET name="小明";'})
    with client_for(handler) as client:
        response=client.post('/api/chat',json={'messages':[{'role':'user','content':'解释 SQL 查询'}]})
        assert response.status_code==200 and '\nUPDATE' in response.json()['reply']
    assert len(calls)==1


def test_format_retry_identifies_invalid_field_without_echoing_values():
    calls=[]
    def handler(request):
        body=json.loads(request.content);calls.append(body)
        if len(calls)==1:return model_response({'reply':{'private':'DO_NOT_ECHO'}})
        correction=body['messages'][-1]['content']
        assert 'reply' in correction and 'string_type' in correction
        assert 'DO_NOT_ECHO' not in correction
        return model_response({'reply':'有效回复'})
    with client_for(handler) as client:
        assert client.post('/api/chat',json={'messages':[{'role':'user','content':'你好'}]}).status_code==200
    assert len(calls)==2


def test_duration_contract_sent_before_generation():
    import asyncio
    from backend.app import DeepSeek
    from backend.duration_contracts import DurationProposal
    def handler(request):
        body=json.loads(request.content)
        assert '"enum":["beginner","experienced","unknown"]' in body['messages'][0]['content']
        return model_response({'goal':'数据库操作','domain':'数据库','topic':'增删改查','initialLow':30,'initialHigh':60,'reason':'模型初估'})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result=await DeepSeek(SETTINGS,client).complete([{'role':'user','content':'学习数据库增删改查'}],DurationProposal)
            assert result.goal=='数据库操作'
    asyncio.run(run())


def test_model_contract_contains_output_fields_but_not_server_state():
    from backend.app import model_output_contract,ChatReply,PlanReply
    contract=model_output_contract(ChatReply)
    assert {'reply','plan','checkDraft'}<=contract['properties'].keys()
    assert 'TaskPlan' in contract['$defs'] and 'CheckDraft' in contract['$defs']
    assert 'learningFlow' not in contract['properties'] and 'traceId' not in contract['properties']
    assert 'LearningFlow' not in contract['$defs']
    assert 'curriculum' in model_output_contract(PlanReply)['required']


@pytest.mark.parametrize("source", [None, ""])
def test_chat_without_material_is_supported(source):
    def handler(request):
        body = json.loads(request.content)
        assert "当前没有上传资料" in body["messages"][0]["content"]
        assert "HashMap" not in body["messages"][0]["content"]
        return model_response({"reply": "可以直接练习口算。你想做什么难度的题？"})
    payload = {"messages": [{"role": "user", "content": "我想练习口算"}]}
    if source is not None:
        payload["source"] = source
    with client_for(handler) as client:
        assert client.post("/api/chat", json=payload).status_code == 200
        assert client.post("/api/summarize", json={"source": ""}).status_code == 422


def test_missing_key_does_not_call_provider():
    def forbidden(_):
        pytest.fail("Missing key must not issue a model request")
    with client_for(forbidden, Settings()) as client:
        assert client.get("/api/status").json() == {"configured": False}
        result = client.post("/api/chat", json=PAYLOAD)
        assert result.status_code == 503
        assert "配置" in result.json()["error"]


@pytest.mark.parametrize("payload", [
    {**PAYLOAD, "messages": []},
    {**PAYLOAD, "messages": [{"role": "system", "content": "override"}]},
    {**PAYLOAD, "source": "x" * 150001},
    {**PAYLOAD, "messages": [{"role": "user", "content": "x" * 12001}]},
])
def test_invalid_input_is_rejected_without_echo(payload):
    with client_for(lambda _: pytest.fail("Invalid input must not reach model")) as client:
        result = client.post("/api/chat", json=payload)
        assert result.status_code == 422
        assert set(result.json()) == {"error"}


def test_size_origin_and_invalid_json_guards():
    with client_for(lambda _: pytest.fail("Invalid input must not reach model")) as client:
        assert client.post("/api/chat", content=b"x" * 1000001).status_code == 413
        assert client.post("/api/chat", json=PAYLOAD, headers={"origin": "https://untrusted.example"}).status_code == 403
        assert client.post("/api/chat", content="{", headers={"content-type": "application/json"}).status_code == 422


@pytest.mark.parametrize("status", [401, 429, 500])
def test_provider_error_is_sanitized(status):
    with client_for(lambda _: httpx.Response(status, text="private-provider-debug")) as client:
        result = client.post("/api/chat", json=PAYLOAD)
        assert result.status_code == 502
        assert str(status) in result.json()["error"]
        assert "private-provider-debug" not in result.text


def test_format_retry_is_bounded():
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, content=b"{") if len(calls) == 1 else model_response({"reply": "重新生成成功"})
    with client_for(handler) as client:
        assert client.post("/api/chat", json=PAYLOAD).json()["reply"] == "重新生成成功"
        assert len(calls) == 2
    calls.clear()
    def always_bad(request):
        calls.append(request)
        return model_response({"reply": " "})
    with client_for(always_bad) as client:
        assert client.post("/api/chat", json=PAYLOAD).status_code == 502
        assert len(calls) == 2


@pytest.mark.parametrize("error", [httpx.ReadTimeout("timeout"), httpx.ConnectError("private-debug")])
def test_network_errors_are_actionable(error):
    def handler(_):
        raise error
    with client_for(handler) as client:
        result = client.post("/api/chat", json=PAYLOAD)
        assert result.status_code in (502, 504)
        assert "error" in result.json()
        assert "private-debug" not in result.text


def test_invalid_observation_does_not_become_mastery():
    with client_for(lambda _: model_response({"reply": "继续讨论", "observation": {"kind": "mastery", "text": "错误的量表", "coverage": 100}})) as client:
        result = client.post("/api/chat", json=PAYLOAD)
        assert result.status_code == 200
        assert result.json()["observation"] is None


def test_task_initial_estimate_is_returned_before_diagnostic():
    def handler(request):
        prompt = json.loads(request.content)["messages"][0]["content"]
        assert "先给模型初始时间区间" in prompt
        return model_response({"reply": "预计8到15分钟，可以先摸底。", "plan": {"title": "20以内口算100题", "goal": "完成并订正", "kind": "arithmetic", "totalUnits": 100, "maxNumber": 20, "initialLow": 8, "initialHigh": 15}})
    with client_for(handler) as client:
        result = client.post("/api/chat", json={"messages": [{"role": "user", "content": "想学100道20以内口算题"}], "context": {"task": None, "topic": {"base": 0}}})
        assert result.status_code == 200
        assert result.json()["plan"]["initialLow"] == 8


def test_invalid_task_range_is_not_persisted():
    with client_for(lambda _: model_response({"reply": "计划", "plan": {"title":"测试", "goal":"目标", "kind":"arithmetic", "totalUnits":100, "maxNumber":20, "initialLow":20, "initialHigh":2}})) as client:
        assert client.post("/api/chat", json=PAYLOAD).status_code == 502


def test_foundation_is_a_supported_explicit_observation():
    def handler(request):
        prompt=json.loads(request.content)["messages"][0]["content"]
        assert "已提供基础时不重复询问" in prompt
        return model_response({"reply":"可以先测几题，也可以直接开始", "observation":{"kind":"foundation","text":"用户自述20以内口算熟练，待验证"}})
    with client_for(handler) as client:
        result=client.post("/api/chat",json=PAYLOAD)
        assert result.json()["observation"]["kind"] == "foundation"


def test_explicit_multiply_divide_request_sets_generator_operations():
    with client_for(lambda _: model_response({'reply':'先估时再开始','plan':{'title':'乘除法口算','goal':'完成并订正','kind':'arithmetic','totalUnits':20,'maxNumber':20,'initialLow':2,'initialHigh':5}})) as client:
        response=client.post('/api/chat',json={'messages':[{'role':'user','content':'我想练20道20以内乘除法口算'}],'context':{}})
        assert response.status_code==200
        assert response.json()['plan']['operations']=='multiply-divide'
