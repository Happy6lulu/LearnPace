"""Query-local BM25 + Chroma candidates ranked solely by weighted RRF."""
from collections import Counter, defaultdict
import math
import re

from backend import chroma_index
from backend.agent_trace import traced,annotate,query_fingerprint

TOKEN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*(?:[.:/\-][A-Za-z0-9_]+)*[+#]*|\d+(?:\.\d+)*|[\u3400-\u9fff]+')
STOP = {'什么', '怎么', '如何', '这个', '一下', '一个', '可以', '时候'}


def tokenize(text):
    result=[]
    for match in TOKEN.finditer(text):
        word=match.group()
        if '\u3400' <= word[0] <= '\u9fff':
            result.extend(part for part in ([word] if len(word)==1 else
                          [word[i:i+2] for i in range(len(word)-1)]) if part not in STOP)
        else:
            result.append(word.casefold())
    return result


class BM25:
    """Keep query postings, not all document bodies; stats cover the eligible corpus."""
    def __init__(self, query):
        self.terms=set(tokenize(query))
        self.postings=defaultdict(dict)
        self.lengths={}
        self.payloads={}
        self.count=0
        self.total_length=0

    def add(self, identity, text, payload):
        tokens=Counter(tokenize(text));length=sum(tokens.values())
        self.count+=1;self.total_length+=length
        overlap=self.terms & tokens.keys()
        if overlap:
            self.lengths[identity]=length;self.payloads[identity]=payload
            for term in sorted(overlap):self.postings[term][identity]=tokens[term]

    def rank(self, limit=20):
        if not self.count or not self.total_length:return []
        average=self.total_length/self.count;scores=defaultdict(float)
        for term,posting in self.postings.items():
            idf=math.log(1+(self.count-len(posting)+0.5)/(len(posting)+0.5))
            for identity,frequency in posting.items():
                scores[identity]+=idf*frequency*2.2/(frequency+1.2*(0.25+0.75*self.lengths[identity]/average))
        return [(self.payloads[identity],score) for identity,score in
                sorted(scores.items(),key=lambda item:(-item[1],item[0]))[:limit] if score>0]


def fuse(lexical, semantic, limit=5):
    candidates={}
    for route,hits,weight in [('bm25',lexical,0.55),('vector',semantic,0.45)]:
        for rank,(payload,score) in enumerate(hits,1):
            identity=payload['_hybridId']
            entry=candidates.setdefault(identity,{'payload':payload,'fusion':0.,'routes':{}})
            entry['fusion']+=weight/(60+rank)
            entry['routes'][route]={'rank':rank,'score':float(score)}
    ranked=[]
    for identity,entry in candidates.items():
        payload=entry['payload'];score=entry['fusion']
        # Remove internal IDs and preserve raw vector score separately from fusion.
        output={k:v for k,v in payload.items() if k!='_hybridId'}
        output['retrieval']={'method':'bm25-chroma-rrf-v2','routes':entry['routes'],
                             'fusionScore':score,'score':score}
        output['similarity']=entry['routes'].get('vector',{}).get('score')
        ranked.append((score,identity,output))
    ordered=sorted(ranked,key=lambda item:(-item[0],item[1]))
    annotate(fusionRanking=[{'id':identity,'sourceRecordId':payload.get('id'),
             'rank':rank,'score':score,'routes':payload['retrieval']['routes']}
             for rank,(score,identity,payload) in enumerate(ordered,1)],
             adoptedRecordIds=[identity for _,identity,_ in ordered[:limit]])
    return [(payload,score) for score,_,payload in ordered[:limit]]


@traced('retrieval.hybrid')
def search(engine, learner, scope, batches, query, limit=5, minimum=0.55, where=None, eligible=None):
    annotate(query=query_fingerprint(query),queryConditions={'scope':scope,'learnerScoped':True,
             'where':where,'minimumVectorSimilarity':minimum,'topK':limit,'candidatesPerRoute':20},
             weights={'bm25':0.55,'vector':0.45,'rrfK':60})
    lexical=BM25(query)
    def indexed_batches():
        for batch in batches:
            indexed=[]
            for identity,text,payload in batch:
                enriched=payload|{'_hybridId':identity}
                if eligible is None or eligible(payload):lexical.add(identity,text,enriched)
                indexed.append((identity,text,enriched))
            yield indexed
    semantic=chroma_index.search(engine,learner,scope,indexed_batches(),query,
                                 limit=20,minimum=minimum,where=where)
    # Chroma filters and lexical eligibility must describe the same corpus.
    if eligible is not None:semantic=[hit for hit in semantic if eligible(hit[0])]
    lexical_hits=lexical.rank()
    annotate(corpusRecords=lexical.count,
             bm25Candidates=[{'id':p['_hybridId'],'rank':i,'score':s} for i,(p,s) in enumerate(lexical_hits,1)],
             vectorCandidates=[{'id':p['_hybridId'],'rank':i,'score':s} for i,(p,s) in enumerate(semantic,1)])
    return fuse(lexical_hits,semantic,limit)
