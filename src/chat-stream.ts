import type { ModelReply } from './conversation';

export async function streamChat(body: unknown, onPreview: (text:string)=>void): Promise<ModelReply> {
  let response: Response;
  try {
    response=await fetch('/api/chat/stream',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(240000)});
  } catch { throw new Error('暂时无法连接服务，请重试。'); }
  if(!response.ok){
    const data=await response.json().catch(()=>null);
    throw new Error(data?.error || '回复请求失败，请重试。');
  }
  if(!response.headers.get('content-type')?.includes('text/event-stream') || !response.body)throw new Error('服务未返回流式回复，请重启后端后重试。');
  const reader=response.body.getReader();
  const decoder=new TextDecoder();
  let buffer='';
  try {
    while(true){
      const {value,done}=await reader.read();
      buffer+=decoder.decode(value,{stream:!done}).replace(/\r\n/g,'\n');
      let end:number;
      while((end=buffer.indexOf('\n\n'))>=0){
        const frame=buffer.slice(0,end);buffer=buffer.slice(end+2);
        const kind=frame.split('\n').find(l=>l.startsWith('event:'))?.slice(6).trim();
        const data=frame.split('\n').filter(l=>l.startsWith('data:')).map(l=>l.slice(5).trimStart()).join('\n');
        if(!data)continue;
        const payload=JSON.parse(data);
        if(kind==='error')throw new Error(payload.error || '回复中断，请重试。');
        if(kind==='preview' && typeof payload.text==='string')onPreview(payload.text);
        if(kind==='done'){
          if(typeof payload.reply!=='string'||!payload.reply.trim())throw new Error('回复不完整，请重试。');
          return payload;
        }
      }
      if(done)throw new Error('回复连接中断，请重试。');
    }
  } finally { await reader.cancel().catch(()=>{}); reader.releaseLock(); }
}
