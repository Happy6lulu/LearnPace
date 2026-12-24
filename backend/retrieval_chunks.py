"""Structure-aware, verbatim spans and bounded adjacent-context expansion."""
import re


def split_text(text, max_chars=480, overlap=60):
    """Keep paragraphs/headings/fenced blocks intact when they fit the hard cap.

    Oversized units split at sentence/line boundaries, with bounded overlap.
    All offsets refer to the untouched input; no synthetic heading/fence text.
    """
    units=[];start=0;position=0;fence=None
    for line in text.splitlines(keepends=True):
        marker=re.match(r'^\s{0,3}(`{3,}|~{3,})',line)
        heading=re.match(r'^\s{0,3}#{1,6}\s',line)
        if fence is None and (marker or heading):
            if position>start:units.append((start,position))
            start=position
        position+=len(line)
        if marker:
            token=marker.group(1)
            if fence is None:fence=token
            elif token[0]==fence[0] and len(token)>=len(fence):
                fence=None;units.append((start,position));start=position
        elif fence is None and not line.strip():
            units.append((start,position));start=position
    if start<len(text):units.append((start,len(text)))
    spans=[]
    for start,end in units:
        while end-start>max_chars:
            stop=start+max_chars
            boundaries=list(re.finditer(r'[。！？.!?](?:\s|$)|\n',text[start+max_chars//2:stop]))
            if boundaries:stop=start+max_chars//2+boundaries[-1].end()
            spans.append((start,stop))
            start=max(start+1,stop-overlap)
        if text[start:end].strip():spans.append((start,end))
    # Pack small neighboring units, but never join across a new heading or fence.
    packed=[]
    for start,end in spans:
        protected=re.match(r'^\s{0,3}(?:#{1,6}\s|`{3,}|~{3,})',text[start:end])
        if packed and not protected and start==packed[-1][1] and end-packed[-1][0]<=max_chars:
            packed[-1]=(packed[-1][0],end)
        else:packed.append((start,end))
    return [{'start':start,'end':end,'text':text[start:end]} for start,end in packed if text[start:end].strip()]


def with_context(text, spans, base=0, group='', max_chars=1600):
    result=[]
    for i,span in enumerate(spans):
        start=span['start'];end=span['end']
        # Include whole immediate neighbors only; never cut a code block to fit.
        for neighbor in (i-1,i+1):
            if 0<=neighbor<len(spans):
                lo=min(start,spans[neighbor]['start']);hi=max(end,spans[neighbor]['end'])
                if hi-lo<=max_chars:start,end=lo,hi
        result.append(span|{'start':base+span['start'],'end':base+span['end'],
            '_context':{'group':group,'start':base+start,'end':base+end,'text':text[start:end]}})
    return result


def expand_hits(hits, budget=6000, max_window=2400):
    """Keep RRF selection order; merge overlapping windows without duplicate text."""
    output=[]
    for hit in hits:
        core_start=hit.get('excerptStartChar',hit.get('offset',0))
        core_end=hit.get('excerptEndChar',core_start+len(hit['text']))
        context=hit.get('_context',{'group':'','start':core_start,'end':core_end,'text':hit['text']})
        match={'start':core_start,'end':core_end,'retrieval':hit.get('retrieval')}
        for window in (context,context|{'start':core_start,'end':core_end,'text':hit['text']}):
            overlaps=[item for item in output if item['_group']==window['group'] and
                      item['excerptStartChar']<=window['end'] and item['excerptEndChar']>=window['start']]
            start=min([window['start']]+[item['excerptStartChar'] for item in overlaps])
            end=max([window['end']]+[item['excerptEndChar'] for item in overlaps])
            used=sum(len(item['text']) for item in output if item not in overlaps)
            if end-start>max_window or used+end-start>budget:continue
            pieces=[(window['start'],window['text'])]+[(item['excerptStartChar'],item['text']) for item in overlaps]
            combined='';cursor=start
            for offset,text in sorted(pieces):
                skip=max(0,cursor-offset)
                if skip<len(text):combined+=text[skip:];cursor=offset+len(text)
            primary=overlaps[0] if overlaps else {k:v for k,v in hit.items() if k!='_context'}
            matches=[m for item in overlaps for m in item['matchedRanges']]+[match]
            merged=primary|{'_group':window['group'],'text':combined,'offset':start,
                            'excerptStartChar':start,'excerptEndChar':end,'matchedRanges':matches,
                            'contextExpanded':start<core_start or end>core_end}
            if overlaps:
                position=output.index(overlaps[0]);output=[item for item in output if item not in overlaps]
                output.insert(position,merged)
            else:output.append(merged)
            break
    return [{k:v for k,v in item.items() if k!='_group'} for item in output]
