import base64
import asyncio
import json

import httpx

from backend.github_tools import github_tool
from backend.test_app import client_for, model_response



def tool_response(name=None,arguments=None,call_id='call_1'):
    message={'role':'assistant','content':None if name else '资料已足够。'}
    if name:message['tool_calls']=[{'id':call_id,'type':'function','function':{'name':name,'arguments':json.dumps(arguments or {})}}]
    return httpx.Response(200,json={'choices':[{'finish_reason':'tool_calls' if name else 'stop','message':message}]})
def file_response(path, content):
    return httpx.Response(200, json={"type":"file", "encoding":"base64", "size":len(content), "content":base64.b64encode(content.encode()).decode(), "html_url":f"https://github.com/feuyeux/hello-claude-code/blob/master/{path}"})


def test_github_read_and_followup_sources_and_check():
    calls = []
    def handler(request):
        calls.append(str(request.url))
        if request.url.host == "api.github.com":
            path = str(request.url.path).split("/contents/")[-1]
            if not path:
                return httpx.Response(200, json=[])
            return file_response(path, "学习资料内容")
        body = json.loads(request.content)
        prompt = body["messages"][0]["content"]
        if "选择只读 GitHub 工具" in prompt:
            user = json.loads(body["messages"][1]["content"])
            if user["question"] == "解释源码" and not any(json.loads(m["content"]).get("path") == "src/main.ts" for m in body["messages"] if m["role"] == "tool"):
                return tool_response("github_read", {"repo":"feuyeux/hello-claude-code", "path":"src/main.ts"})
            return tool_response()
        assert "学习资料内容" in prompt
        return model_response({"reply":"这是项目讲解，你能复述吗？", "asksCheck":True, "plan":{"title":"学习项目", "goal":"理解架构", "kind":"learning", "initialLow":30, "initialHigh":60}})
    with client_for(handler) as client:
        first = client.post("/api/chat", json={"messages":[{"role":"user", "content":"学习 https://github.com/feuyeux/hello-claude-code"}]}).json()
        assert first["github"]["repo"] == "feuyeux/hello-claude-code"
        assert first["sources"][0]["path"] == "README.md"
        assert first["asksCheck"] is True
        second = client.post("/api/chat", json={"context":{"github":first["github"]}, "messages":[{"role":"user", "content":"解释源码"}]}).json()
        assert [s["path"] for s in second["sources"]] == ["README.md", "src/main.ts"]
        assert sum("/contents/" in url for url in calls) == 3


def test_search_results_can_be_carried_into_followup():
    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"items":[{"full_name":"user/example", "description":"教程"}]})
        body=json.loads(request.content)
        if "选择只读 GitHub 工具" in body["messages"][0]["content"]:
            info=json.loads(body["messages"][1]["content"])
            return tool_response() if info["results"] or info["candidates"] or any(m["role"]=="tool" for m in body["messages"]) else tool_response("github_search", {"query":"example"})
        return model_response({"reply":"请选一个仓库。"})
    with client_for(handler) as client:
        result=client.post("/api/chat",json={"messages":[{"role":"user","content":"搜索 GitHub example"}]}).json()
        assert result["github"]["candidates"][0]["repo"] == "user/example"
        assert result["sources"][0]["url"] == "https://github.com/user/example"
        assert client.post("/api/chat",json={"context":{"github":result["github"]},"messages":[{"role":"user","content":"第一个"}]}).status_code == 200


def test_tool_rejects_invalid_paths_and_does_not_forward_secrets():
    seen=[]
    def handler(request):
        seen.append(request)
        return httpx.Response(403)
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert "error" in await github_tool(client,"read",repo="user/repo",path="../secret.md")
            assert "error" in await github_tool(client,"read",repo="user/repo",path="image.png")
            assert not seen
            assert "403" in (await github_tool(client,"read",repo="user/repo",path="README.md"))["error"]
            assert "authorization" not in seen[0].headers
    asyncio.run(run())


def test_github_failure_is_reported_to_model():
    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(404)
        prompt=json.loads(request.content)["messages"][0]["content"]
        if "选择只读 GitHub 工具" in prompt:
            return tool_response()
        assert "404" in prompt
        return model_response({"reply":"无法读取仓库，请检查链接。"})
    with client_for(handler) as client:
        result=client.post("/api/chat",json={"messages":[{"role":"user","content":"学习 https://github.com/user/missing"}]}).json()
        assert result["sources"] == []
        assert "无法读取" in result["reply"]


def test_missing_initial_plan_gets_a_model_estimate():
    def handler(request):
        if request.url.host == "api.github.com":
            return file_response("README.md", "项目介绍")
        prompt=json.loads(request.content)["messages"][0]["content"]
        if "选择只读 GitHub 工具" in prompt:
            return tool_response()
        if "粗略初始时间" in prompt:
            return model_response({"title":"学习项目","goal":"了解架构","kind":"learning","initialLow":30,"initialHigh":60})
        return model_response({"reply":"从项目介绍开始。"})
    with client_for(handler) as client:
        result=client.post("/api/chat",json={"context":{"topic":{"base":0}},"messages":[{"role":"user","content":"学习 https://github.com/feuyeux/hello-claude-code"}]}).json()
        assert result["plan"]["initialLow"] == 30


def test_readme_only_does_not_stop_detailed_explanation():
    def handler(request):
        if request.url.host == "api.github.com":
            path=str(request.url.path).split("/contents/")[-1]
            if path == "":
                return httpx.Response(200,json=[{"name":"deep_dive","path":"deep_dive","type":"dir"}])
            if path == "deep_dive":
                return httpx.Response(200,json=[{"name":"08-tools-and-permissions.md","path":"deep_dive/08-tools-and-permissions.md","type":"file"}])
            return file_response(path,"工具调度的实际细节")
        prompt=json.loads(request.content)["messages"][0]["content"]
        if "选择只读 GitHub 工具" in prompt:
            return tool_response()
        assert "工具调度的实际细节" in prompt
        return model_response({"reply":"基于分析文档讲解工具调度。"})
    state={"repo":"feuyeux/hello-claude-code","files":[{"path":"README.md","content":"概览","url":"https://github.com/feuyeux/hello-claude-code/blob/master/README.md"}]}
    with client_for(handler) as client:
        result=client.post("/api/chat",json={"context":{"github":state},"messages":[{"role":"user","content":"请深入讲解工具的工作机制"}]}).json()
        assert any(s["path"] == "deep_dive/08-tools-and-permissions.md" for s in result["sources"])


def test_read_file_from_requested_line():
    text="".join(f"line {i}\n" for i in range(1,601))
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:file_response("src/main.ts",text))) as client:
            result=await github_tool(client,"read",repo="feuyeux/hello-claude-code",path="src/main.ts",start_line=400)
            assert result["content"].startswith("line 400\n")
            assert result["firstLine"] == 400
            assert "#L400-" in result["url"]
    asyncio.run(run())


def test_large_source_file_can_be_read_in_bounded_slices():
    text="".join(f"line {i}: " + "a" * 70 + "\n" for i in range(1,12001))
    calls=[]
    def handler(request):
        calls.append(request)
        if "/git/blobs/" in request.url.path:
            return httpx.Response(200,content=text.encode())
        return httpx.Response(200,json={"type":"file","size":len(text),"encoding":"none","sha":"a"*40,"html_url":"https://github.com/feuyeux/hello-claude-code/blob/master/src/main.ts"})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result=await github_tool(client,"read",repo="feuyeux/hello-claude-code",path="src/main.ts",start_line=400)
            assert result["content"].startswith("line 400:")
            assert len(result["content"]) == 10000
            assert result["truncated"] is True
            assert len(calls) == 2
            assert calls[1].headers["accept"] == "application/vnd.github.raw+json"
    asyncio.run(run())
