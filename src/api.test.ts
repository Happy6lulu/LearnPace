import { afterEach, describe, expect, it, vi } from 'vitest';
import { chat } from './api';
import { createSession } from './conversation';
afterEach(()=>vi.unstubAllGlobals());
describe('chat response recovery',()=>{
 it('delegates historical estimates to the server instead of bypassing the agents',async()=>{
  const session=createSession({source:''});
  session.history=[{id:'past',sessionId:'older',topicId:'arithmetic-20-100',title:'历史练习',signature:'arithmetic-v1:add-subtract:20:100:complete-and-correct',seconds:120,baseline:{low:1,high:4},personalized:{low:1,high:4},at:session.createdAt-100,passed:true,disputed:false,timeValid:true,calibrationEligible:true,timedAttempts:100,totalAttempts:100,evidenceIds:[]}];
  const fetcher=vi.fn().mockResolvedValue(new Response(JSON.stringify({reply:'服务器预测',durationForecast:{low:1.6,high:2.5,sampleCount:1,basis:'personal-history',reason:'合格历史'}}),{status:200}));vi.stubGlobal('fetch',fetcher);
  const result=await chat(session,'100道20以内口算');
  expect(fetcher).toHaveBeenCalledTimes(1);expect(result.durationForecast?.sampleCount).toBe(1);
 });
 it('submits shortcut text in one request',async()=>{
  const request=vi.fn().mockResolvedValue(new Response(JSON.stringify({reply:'换一种解释'}),{status:200}));vi.stubGlobal('fetch',request);
  expect((await chat(createSession(),'换种解释')).reply).toBe('换一种解释');
  expect(request).toHaveBeenCalledTimes(1);
  expect(JSON.parse(request.mock.calls[0][1].body).messages.at(-1)).toEqual({role:'user',content:'换种解释'});
 });
 it('reports empty HTTP responses without exposing JSON parser errors',async()=>{
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response('',{status:502})));
  await expect(chat(createSession(),'带我学')).rejects.toThrow('服务返回不完整');
 });
 it('rejects empty replies and preserves server error messages',async()=>{
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response('{"reply":""}',{status:200})));
  await expect(chat(createSession(),'带我学')).rejects.toThrow('完整回复');
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response('{"error":"模型响应超时，请重试。"}',{status:502})));
  await expect(chat(createSession(),'带我学')).rejects.toThrow('模型响应超时');
 });
});
