import { describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { createElement } from 'react';
import { getPageRange, PageRangeFields, PageRangeRetry } from './page-range';
import { Modal } from './modal';
import { submitImport, retryImport, type ImportJob } from './material-imports';
describe('PDF range choice and modal exit',()=>{
 it('validates inclusive ranges before upload',()=>{
  expect(getPageRange('15','30')).toEqual({pageStart:15,pageEnd:30});
  for(const [start,end] of [['',''],['0','2'],['4','3'],['1','501'],['1.5','3'],['1','Infinity']])expect(()=>getPageRange(start,end)).toThrow();
  expect(getPageRange('501','502')).toEqual({pageStart:501,pageEnd:502});
 });
 it('keeps full upload optional and sends a range only when chosen',async()=>{
  const fetcher=vi.fn().mockImplementation(async()=>new Response('{}'));vi.stubGlobal('fetch',fetcher);
  try{
   const file=new File(['pdf'],'book.pdf');
   await submitImport(file,'session','full');await submitImport(file,'session','part',{pageStart:15,pageEnd:30});
   expect((fetcher.mock.calls[0][1].body as FormData).has('pageStart')).toBe(false);
   expect((fetcher.mock.calls[1][1].body as FormData).get('pageStart')).toBe('15');
   await retryImport({id:'old',stateVersion:4} as ImportJob,{pageStart:2,pageEnd:3});
   expect(JSON.parse(fetcher.mock.calls[2][1].body)).toEqual({stateVersion:4,pageStart:2,pageEnd:3});
  }finally{vi.unstubAllGlobals();}
 });
 it('renders a visible, enabled close action for every shared modal',()=>{
  for(const title of ['当前学习资料','资料与后台任务','过去的学习对话','修正本次有效学习时间','这条判断，从哪里来','历史详情']){
   const html=renderToStaticMarkup(createElement(Modal,{title,close:()=>{},children:'内容'}));
   expect(html).toContain('aria-label="关闭弹窗"');expect(html).toContain('<span>关闭</span>');expect(html).not.toContain('disabled');
  }
  const fields=renderToStaticMarkup(createElement(PageRangeFields,{start:'',end:'',onChange:()=>{}}));
  expect(fields).toContain('PDF 页面顺序');
  const retry=renderToStaticMarkup(createElement(PageRangeRetry,{onRetry:async()=>{}}));
  expect(retry).toContain('无需重新上传');expect(retry).toContain('按指定范围继续');
 });
});
