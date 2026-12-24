import { useState } from 'react';
export type PageRange = {pageStart:number;pageEnd:number};
export function getPageRange(start:string,end:string):PageRange {
  if(!/^\d+$/.test(start)||!/^\d+$/.test(end))throw new Error('请填写起始页和结束页。');
  const pageStart=Number(start),pageEnd=Number(end);
  if(!Number.isSafeInteger(pageStart)||!Number.isSafeInteger(pageEnd)||pageStart<1||pageEnd<pageStart||pageEnd-pageStart+1>500)throw new Error('起始页须大于零，结束页不能早于起始页，每次最多选择 500 页。');
  return {pageStart,pageEnd};
}
export function PageRangeFields({start,end,onChange}:{start:string;end:string;onChange:(start:string,end:string)=>void}) {
  return <div className="page-range"><label>起始页<input aria-label="起始页" type="number" min="1" step="1" value={start} onChange={e=>onChange(e.target.value,end)}/></label><label>结束页<input aria-label="结束页" type="number" min="1" step="1" value={end} onChange={e=>onChange(start,e.target.value)}/></label><small>按 PDF 页面顺序计数（从 1 开始），可能与书中印刷页码不同。每次最多 500 页、15 万字符。</small></div>;
}

export function PageRangeRetry({onRetry}:{onRetry:(range:PageRange)=>Promise<void>}) {
  const [start,setStart]=useState(''),[end,setEnd]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  async function retry(){
    try{const range=getPageRange(start,end);setError('');setBusy(true);await onRetry(range);}
    catch(e){setError((e as Error).message);}finally{setBusy(false);}
  }
  return <div className="range-retry"><p>请指定或缩小页码范围后继续。原文件已保存，无需重新上传。</p><PageRangeFields start={start} end={end} onChange={(a,b)=>{setStart(a);setEnd(b);}}/>{error&&<p role="alert">{error}</p>}<button className="primary" disabled={busy} onClick={()=>void retry()}>{busy?'正在提交…':'按指定范围继续'}</button></div>;
}
