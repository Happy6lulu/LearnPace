"""Subprocess-only fault injector; MockTransport cannot reach a provider."""
import asyncio,json,os,sys
from pathlib import Path
import httpx
from scripts.deepseek_eval_runner import run_campaign

run_id,point,output,marker=sys.argv[1:5]
ack=sys.argv[5] if len(sys.argv)>5 and sys.argv[5]!='-' else None
case_id=sys.argv[6] if len(sys.argv)>6 else 'V2-JUC-01'
counter={'before_send':0}
def hook(name):
    if name=='before_send':counter[name]+=1
    if name==point or (point=='before_send_second' and name=='before_send' and counter[name]==2):os._exit(77)
def handler(req):
    with Path(marker).open('a',encoding='utf-8') as f:f.write('sent\n');f.flush();os.fsync(f.fileno())
    data=json.loads(req.content);payload=json.loads(data['messages'][-1]['content'])
    out={'items':[{'index':i,'met':True,'quote':payload['answer'],'reason':'mock'} for i in range(len(payload['criteria']))],'criticalError':False,'feedback':'mock'}
    return httpx.Response(200,json={'model':'deepseek-v4-pro','usage':{'prompt_tokens':100,'completion_tokens':50,'total_tokens':150},'choices':[{'finish_reason':'stop','message':{'content':json.dumps(out,ensure_ascii=False)}}]})
case_ids=['V2-JUC-01','V2-JUC-02'] if case_id=='TWO' else [case_id]
result=asyncio.run(run_campaign(transport=httpx.MockTransport(handler),case_ids=case_ids,output_dir=Path(output),run_id=run_id,fault_hook=hook,acknowledge_unknown=ack,accept_duplicate_billing=bool(ack)))
print(json.dumps({'status':result['status'],'calls':result['calls']}))
