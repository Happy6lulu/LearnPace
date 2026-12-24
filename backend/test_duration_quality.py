import pytest
from backend.duration_quality import comparable, select_history, DAY_MS
from backend.duration_contracts import DurationProposal


def task(**changes):
    return DurationProposal(**(dict(goal='Python入门',domain='Python',topic='入门',
        difficulty='introductory',foundation='beginner',initialLow=10,initialHigh=20,reason='初估')|changes))


def hit(identity,seconds=100,age=0,**metadata):
    return ({'id':str(identity),'actualSeconds':seconds,'recordedAt':1000*DAY_MS-age*DAY_MS,
             'taskMetadata':dict(domain='Python',topic='入门',difficulty='introductory',foundation='beginner')|metadata},0.01)


@pytest.mark.parametrize('spec',[
    {'difficulty':'advanced'}, {'foundation':'experienced'}, {'assisted':True}, {'scopeChanged':True}])
def test_incompatible_samples_are_not_candidates(spec):
    assert not comparable(task(),spec)


def test_unknown_metadata_does_not_invent_a_conflict():
    assert comparable(task(),{})
    assert comparable(task(difficulty='unknown'),{'difficulty':'advanced'})


@pytest.mark.parametrize('signature,expected',[
    ('arithmetic-v1:add-subtract:20:50:complete-and-correct',True),
    ('arithmetic-v1:add-subtract:20:200:complete-and-correct',True),
    ('arithmetic-v1:add-subtract:20:20:complete-and-correct',False),
    ('arithmetic-v1:add-subtract:100:100:complete-and-correct',False),
    ('arithmetic-v2:multiply:20:100:complete-and-correct',False), ('legacy',False)])
def test_arithmetic_requires_compatible_rules_and_scale(signature,expected):
    current=task(kind='arithmetic',totalUnits=100,maxNumber=20,operations='add-subtract')
    assert comparable(current,{'signature':signature}) is expected


@pytest.mark.parametrize('extreme',[1,10000])
def test_extremes_are_downweighted_only_with_five_other_comparable_peers(extreme):
    normal=[hit(i,100+i) for i in range(5)]
    unusual=hit('extreme',extreme)
    rows=select_history(normal+[unusual],task(),1000*DAY_MS,limit=40)
    marked=next(row for row in rows if row['id']=='extreme')
    assert marked['quality']['unusual'] and marked['quality']['outlierWeight']==0.25
    assert marked['actualSeconds']==extreme  # Original measurement is never rewritten/deleted.
    small=select_history(normal[:4]+[unusual],task(),1000*DAY_MS,limit=40)
    assert not next(row for row in small if row['id']=='extreme')['quality']['unusual']


def test_different_or_unknown_peer_metadata_cannot_label_an_outlier():
    for metadata in ({'topic':'循环'},{'foundation':'unknown'}):
        hits=[hit(i,100+i,**metadata) for i in range(6)]+[hit('slow',10000)]
        result=select_history(hits,task(),1000*DAY_MS,limit=40)
        assert not next(row for row in result if row['id']=='slow')['quality']['unusual']


def test_recent_evidence_is_preferred_without_changing_rrf_or_source():
    older=hit('old',age=90); recent=hit('recent')
    result=select_history([older,recent],task(),1000*DAY_MS)
    assert [row['id'] for row in result]==['recent','old']
    assert result[1]['quality']['recencyWeight']==pytest.approx(0.5)
    assert 'quality' not in older[0]


def test_arithmetic_outliers_compare_per_question_not_total_duration():
    current=task(kind='arithmetic',totalUnits=100,maxNumber=20,operations='add-subtract')
    hits=[]
    for i in range(6):
        count=50 if i<5 else 200
        row,score=hit(i,seconds=count*2)
        row['taskSpec']=f'arithmetic-v1:add-subtract:20:{count}:complete-and-correct'
        hits.append((row,score))
    assert all(not row['quality']['unusual'] for row in select_history(hits,current,1000*DAY_MS,limit=40))
