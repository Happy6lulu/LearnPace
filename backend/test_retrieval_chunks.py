from backend.retrieval_chunks import split_text,with_context,expand_hits


def test_structure_preserves_code_and_original_offsets():
    code='```python\n# code heading is not a section\ndef example():\n    return "ok"\n```\n'
    source='# First\n\n'+('Introduction. '*20)+'\n\n'+code+'\n# Second\n\nExplanation.'
    spans=split_text(source)
    assert any(code in span['text'] for span in spans)
    for span in spans:
        assert span['text']==source[span['start']:span['end']]
        assert len(span['text'])<=480
    assert any(span['text'].startswith('# Second') for span in spans)


def test_oversized_unit_is_bounded_overlapping_and_covers_every_character():
    source='知识解释。'*600
    spans=split_text(source)
    covered=set()
    for span in spans:
        assert span['text']==source[span['start']:span['end']]
        assert len(span['text'])<=480
        covered.update(range(span['start'],span['end']))
    assert covered==set(range(len(source)))
    assert spans[1]['start']<spans[0]['end']


def test_neighbors_expand_and_overlapping_hits_merge_verbatim():
    source='Before.\n\n```python\nuseEffect()\n```\n\nAfter.'
    spans=split_text(source,max_chars=32,overlap=0)
    contextual=with_context(source,spans,base=100,group='version-a')
    hits=[{'text':span['text'],'offset':span['start'],'_context':span['_context'],
           'retrieval':{'rank':i}} for i,span in enumerate(contextual)]
    result=expand_hits(hits)
    assert len(result)==1 and result[0]['text']==source
    assert result[0]['excerptStartChar']==100
    assert result[0]['excerptEndChar']==100+len(source)
    assert len(result[0]['matchedRanges'])==len(hits)
    assert '_context' not in result[0]


def test_context_budget_and_different_sources_never_merge():
    hits=[]
    for i in range(5):
        hits.append({'text':'x'*400,'offset':400,'_context':{
            'group':str(i),'start':0,'end':1200,'text':'x'*1200}})
    results=expand_hits(hits,budget=2000)
    assert sum(len(item['text']) for item in results)<=2000
    assert len(results)==3  # One expanded window, then two complete cores.
    assert all(item['excerptEndChar']-item['excerptStartChar']==len(item['text']) for item in results)
