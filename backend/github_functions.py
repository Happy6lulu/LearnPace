"""Native Chat Completions function calls for bounded public GitHub access."""
import json
import re
from typing import Annotated
import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from backend.github_tools import github_tool
from backend.agent_trace import record,traced

MAX_CALLS=5
class Arguments(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
class Search(Arguments):
    query:Annotated[str,Field(min_length=1,max_length=150)]
class Listing(Arguments):
    repo:Annotated[str,Field(min_length=3,max_length=201)]
    path:Annotated[str,Field(max_length=300)]=''
class Read(Listing):
    path:Annotated[str,Field(min_length=1,max_length=300)]
    startLine:Annotated[int,Field(ge=1,le=100000)]=1

REGISTRY={
    'github_search':('search',Search,'搜索公开 GitHub 仓库，返回最多5个候选仓库。'),
    'github_list':('list',Listing,'查看公开仓库的目录；repo为owner/name，path为空表示根目录。'),
    'github_read':('read',Read,'读取公开仓库文本文件的有界片段，可指定startLine；不执行代码。'),
}
TOOLS=[{'type':'function','function':{'name':name,'description':description,'parameters':schema.model_json_schema()}} for name,(_,schema,description) in REGISTRY.items()]

@traced('model.function_calling')
async def choose_tools(model,messages,tools=None):
    key=model.settings.api_key.get_secret_value()
    if not key:raise HTTPException(503,'请在 .env.local 配置 DEEPSEEK_API_KEY，然后重启后端。')
    try:
        record('model',operation='function-calling',model=model.settings.model)
        response=await model.request_completion(
            {'model':model.settings.model,'messages':messages,'tools':TOOLS if tools is None else tools,'tool_choice':'auto','thinking':{'type':'disabled'},'max_tokens':1500},timeout=20)
        if response.status_code!=200:raise HTTPException(502,f'DeepSeek 工具调用请求失败（{response.status_code}），请稍后重试。')
        choice=response.json()['choices'][0]
        message=choice['message'];calls=message.get('tool_calls') or []
        if not isinstance(message,dict) or not isinstance(calls,list) or len(calls)>MAX_CALLS:raise ValueError()
        if choice.get('finish_reason')!=('tool_calls' if calls else 'stop'):raise ValueError()
        if message.get('content') is not None and not isinstance(message['content'],str):raise ValueError()
        clean=[]
        for call in calls:
            function=call['function']
            if call.get('type')!='function' or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',call['id']):raise ValueError()
            if not isinstance(function['name'],str) or len(function['name'])>100 or not isinstance(function['arguments'],str) or len(function['arguments'])>4000:raise ValueError()
            clean.append({'id':call['id'],'type':'function','function':{'name':function['name'],'arguments':function['arguments']}})
        if len({c['id'] for c in clean})!=len(clean):raise ValueError()
        return {'role':'assistant','content':message.get('content'),'tool_calls':clean}
    except (httpx.TimeoutException,TimeoutError):raise HTTPException(504,'模型工具调用超时，请重试。') from None
    except httpx.RequestError:raise HTTPException(502,'暂时无法连接 DeepSeek，请检查网络后重试。') from None
    except (ValueError,KeyError,IndexError,TypeError,AttributeError):raise HTTPException(502,'模型工具调用格式不完整，请重试。') from None

async def execute_function(client,call):
    function=call['function'];registered=REGISTRY.get(function['name'])
    if not registered:return {'error':'不支持的工具，请仅使用已声明的 GitHub 工具。'}
    action,schema,_=registered
    try:
        args=schema.model_validate_json(function['arguments']).model_dump()
    except (ValidationError,ValueError):return {'error':'工具参数无效，请按工具定义填写参数。'}
    if 'startLine' in args:args['start_line']=args.pop('startLine')
    return await github_tool(client,action,**args)
