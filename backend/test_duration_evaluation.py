import copy
import pytest
from scripts.evaluate_duration import evaluate, metrics, TIMING_BASIS, ALGORITHM


def snapshot():
    record={'id':'complete','local_id':'local','original_session_id':'session','at_ms':300,
        'timing_basis':TIMING_BASIS,'calibration_eligible':True,'passed':True,'time_valid':True,
        'disputed':False,'seconds':60,'signature':'arithmetic-v1:add-subtract:20:10:complete-and-correct',
        'extra':{'timedAttempts':10,'totalAttempts':10}}
    forecast={'id':'forecast','conversation_id':'session','created_ms':100,'result':{
        'algorithmVersion':ALGORITHM,'low':4,'high':6,'basis':'model-initial','sampleIds':[],'sampleCount':0,
        'timingBasis':'unmeasured','task':{'kind':'arithmetic','operations':'add-subtract',
            'maxNumber':20,'totalUnits':10,'initialLow':4,'initialHigh':6}}}
    conversation={'id':'session','is_sample':False,'seconds':80,'displayed_interval':[4,6],
        'first_question_ms':150,'study':{'basis':TIMING_BASIS,'effectiveSeconds':60,
            'waitingSeconds':20,'hiddenSeconds':20,'unclassifiedSeconds':0}}
    return {'completions':[record],'forecasts':[forecast],'conversations':[conversation]}


def with_personal():
    data=snapshot();previous=copy.deepcopy(data['completions'][0])
    previous.update(id='previous',local_id='previous-local',original_session_id='previous-session',at_ms=50)
    data['completions'].append(previous)
    f=data['forecasts'][0]['result'];f.update(low=1,high=3,basis='personal-history',timingBasis=TIMING_BASIS,
        sampleIds=['previous-local'],sampleCount=1)
    data['conversations'][0]['displayed_interval']=[1,3]
    return data


def test_metrics_use_midpoint_mae_inclusive_coverage_and_width():
    result=metrics([{'actual_minutes':1,'forecast':[1,3]},
                    {'actual_minutes':10,'forecast':[8,10]}],'forecast')
    assert result['n']==2 and result['mae_minutes']==1
    assert result['coverage']==1 and result['mean_interval_width_minutes']==2
    assert result['mean_signed_error_minutes']==0
    assert metrics([],'forecast')['mae_minutes'] is None


def test_same_task_paired_comparison_uses_saved_initial_not_cold_start_cohort():
    result=evaluate(with_personal())
    assert result['paired_personal_comparison']['initial']['mae_minutes']==4
    assert result['paired_personal_comparison']['personal']['mae_minutes']==1
    assert result['paired_personal_comparison']['mae_reduction_fraction']==.75
    assert result['paired_personal_comparison']['improved_tasks']==1


def test_reforecast_uses_displayed_interval_not_first_best_or_all_predictions():
    data=with_personal();unused=copy.deepcopy(data['forecasts'][0])
    unused.update(id='unused',created_ms=90);unused['result'].update(low=.5,high=1.5)
    data['forecasts'].append(unused)
    result=evaluate(data)
    assert result['counts']['personal_tasks']==1
    assert result['tasks'][0]['forecast']==[1,3]
    assert result['tasks'][0]['same_session_forecasts']==2


@pytest.mark.parametrize('change',[
    {'calibration_eligible':False},{'timing_basis':'arithmetic-answer-v1'},
    {'disputed':True},{'time_valid':False},{'passed':False},{'seconds':0},
])
def test_invalid_or_legacy_completion_does_not_enter_metrics(change):
    data=snapshot();data['completions'][0].update(change)
    assert evaluate(data)['counts']['paired_completed_tasks']==0


@pytest.mark.parametrize('change',[{'at_ms':110},{'original_session_id':'session'},
                                 {'calibration_eligible':False},
                                 {'signature':'arithmetic-v2:multiply:20:10:complete-and-correct'},
                                 {'signature':'arithmetic-v1:add-subtract:20:100:complete-and-correct'}])
def test_future_same_session_or_invalid_history_cannot_support_personal_result(change):
    data=with_personal();data['completions'][1].update(change)
    assert evaluate(data)['counts']['personal_tasks']==0


def test_forecast_must_precede_practice_and_match_completed_specification():
    for change in ('late','wrong-task'):
        data=snapshot()
        if change=='late':data['forecasts'][0]['created_ms']=160
        else:data['forecasts'][0]['result']['task']['totalUnits']=20
        assert evaluate(data)['counts']['paired_completed_tasks']==0


def test_zero_timed_groups_are_disclosed_and_sensitivity_is_separate():
    data=with_personal();data['completions'][1]['extra']['timedAttempts']=0
    result=evaluate(data)
    assert result['counts']['personal_tasks']==1
    assert result['sensitivity_excluding_zero_timed_tasks']['personal']['n']==1
    assert result['sensitivity_also_excluding_their_history_references']['personal']['n']==0
    data['completions'][0]['extra']['timedAttempts']=5
    assert evaluate(data)['sensitivity_excluding_zero_timed_tasks']['personal']['n']==0


def test_inconsistent_clock_and_demo_session_are_excluded():
    for key,value in [('effectiveSeconds',59),('uncertain',True),('unclassifiedSeconds',1)]:
        data=snapshot();data['conversations'][0]['study'][key]=value
        assert evaluate(data)['counts']['paired_completed_tasks']==0
    data=snapshot();data['conversations'][0]['is_sample']=True
    assert evaluate(data)['counts']['paired_completed_tasks']==0


def test_report_has_no_private_identifiers_or_answers():
    import json
    report=json.dumps(evaluate(with_personal()))
    assert 'previous-local' not in report and 'previous-session' not in report
    assert 'task-01' in report
