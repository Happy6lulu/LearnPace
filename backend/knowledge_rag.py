"""Knowledge-only RRF parent expansion with source validation and token limits."""
from functools import lru_cache
import json
from backend.rag_config import settings
from backend.agent_trace import annotate

@lru_cache(maxsize=4)
def tokenizer(path):
    from tokenizers import Tokenizer
    result=Tokenizer.from_file(path);result.no_truncation();result.no_padding()
    return result

def token_cost(text,path):
    if path:return len(tokenizer(path).encode(text).ids)
    # Conservative UTF-8 byte upper bound; never call this exact model tokens.
    return len(text.encode('utf-8'))+16

def render_parent(parent):
    return f"【原文字符 {parent['excerptStartChar']} 起，父块 {parent['parent_id']}】\n{parent['text']}\n"

def finish(query,hits,parent_loader,limit=None):
    config=settings();limit=min(limit or config['top_k'],config['top_k'])
    candidates=hits[:config['candidates']]
    ranked=candidates
    status={'status':'sufficient','rankingMethod':'weighted_rrf',
            'relevanceVerified':False,'tokenBudget':config['token_budget'],
            'tokenAccounting':'configured_tokenizer' if config['tokenizer_path'] else 'utf8_byte_upper_bound'}
    if not ranked:
        status.update(status='insufficient',reason='no_candidates')
    selected=[];seen=set();used=128  # Reserve the partial-source banner and separators.
    for child,_ in ranked:
        parent=parent_loader(child)
        if parent is None or parent['parent_id'] in seen:continue
        entry=parent|{'matchedRanges':[{'start':child['excerptStartChar'],
            'end':child['excerptEndChar'],'retrieval':child.get('retrieval')}],'retrieval':child.get('retrieval'),
            'similarity':child.get('similarity')}
        cost=max(token_cost(render_parent(parent),config['tokenizer_path']),
                 token_cost(json.dumps(entry,ensure_ascii=False),config['tokenizer_path']))
        if used+cost>config['token_budget']:continue
        seen.add(parent['parent_id']);used+=cost
        selected.append(entry)
        if len(selected)>=limit:break
    if not selected and status['status']=='sufficient':status.update(status='insufficient',reason='no_valid_parent_within_budget')
    status['usedTokensOrUpperBound']=used
    annotate(knowledgeRag=status,parentIds=[item['parent_id'] for item in selected])
    return {'chunks':selected,'ragStatus':status,'hasMore':False}


def prepare_source(body,store):
    """Knowledge context only; duration proposal/history/cold start stay untouched."""
    import hashlib
    from backend.rag_parents import ParentStore
    from backend.hybrid_retrieval import search
    sid=body.context['sessionId'];source=body.source
    with store.engine.connect() as db:store.owner(db,sid)
    version=hashlib.sha256(source.encode()).hexdigest()
    parents=ParentStore(store.engine,store.learner,'session-source:'+sid)
    children=parents.children(source,0,version,{'version_id':version,'sourceHash':version})
    def batches():
        for start in range(0,len(children),128):
            yield [(version+':'+str(span['start']),span['text'],{
                'text':span['text'],'version_id':version,'parent_id':span['parent_id'],
                'excerptStartChar':span['start'],'excerptEndChar':span['end']}) for span in children[start:start+128]]
    query=body.messages[-1].content[:2000]
    hits=search(store.engine,store.learner,'session-source:'+sid,batches(),query,
                limit=settings()['candidates'])
    def load(child):
        with store.engine.connect() as db:store.owner(db,sid)
        parent=parents.get(child['parent_id'])
        if not parent or parent['version_id']!=version:return None
        if source[parent['excerptStartChar']:parent['excerptEndChar']]!=parent['text']:return None
        return parent
    result=finish(query,hits,load)
    if result['ragStatus']['status']=='insufficient':return '',result['ragStatus']
    return '【仅提供相关父块，未覆盖全文】\n'+''.join(render_parent(p) for p in result['chunks']),result['ragStatus']
