import { afterEach, describe, expect, it, vi } from 'vitest';
import { streamChat } from './chat-stream';
afterEach(()=>vi.unstubAllGlobals());
const event=(kind:string,data:unknown)=>`event: ${kind}\ndata: ${JSON.stringify(data)}\n\n`;
describe('streamed chat',()=>{
  it('shows preview before completion across split Chinese UTF-8 packets',async()=>{
    let control!:ReadableStreamDefaultController<Uint8Array>;
    const stream=new ReadableStream<Uint8Array>({start(c){control=c;}});
    vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response(stream,{headers:{'content-type':'text/event-stream'}})));
    const preview=vi.fn();const result=streamChat({},preview);
    const bytes=new TextEncoder().encode(event('preview',{text:'中文\n    print(i)'}));
    for(const byte of bytes)control.enqueue(Uint8Array.of(byte));
    await vi.waitFor(()=>expect(preview).toHaveBeenCalledWith('中文\n    print(i)'));
    control.enqueue(new TextEncoder().encode(event('done',{reply:'中文\n    print(i)',observation:null})));
    control.close();
    expect((await result).reply).toContain('print(i)');
  });
  it('rejects disconnection or an error after a partial preview',async()=>{
    for(const tail of ['',event('error',{error:'模型超时'})]){
      vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response(event('preview',{text:'半段'})+tail,{headers:{'content-type':'text/event-stream'}})));
      await expect(streamChat({},vi.fn())).rejects.toThrow(tail?'模型超时':'连接中断');
    }
  });
  it('preserves pre-stream HTTP errors',async()=>{
    vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response('{"error":"缺少密钥"}',{status:503})));
    await expect(streamChat({},vi.fn())).rejects.toThrow('缺少密钥');
  });
});
