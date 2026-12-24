"""Check evaluation math independently of retrieval output or model quality."""
import pytest
from scripts.evaluate_resume import ranking_metrics, percentile, validate_labels


def test_recall_and_hit_are_distinct_with_multiple_relevant_passages():
    assert ranking_metrics(['noise', 'a', 'a', 'other'], ['a', 'b']) == {
        'recall_at_5': .5, 'hit_at_5': 1., 'mrr_at_5': .5}


def test_misses_and_relevant_results_outside_cutoff_are_zero():
    assert ranking_metrics(['x'] * 5 + ['a'], ['a']) == {
        'recall_at_5': 0., 'hit_at_5': 0., 'mrr_at_5': 0.}
    assert ranking_metrics([], ['a'])['mrr_at_5'] == 0


def test_first_relevant_result_sets_reciprocal_rank():
    assert ranking_metrics(['x', 'y', 'a', 'b'], ['a', 'b']) == {
        'recall_at_5': 1., 'hit_at_5': 1., 'mrr_at_5': 1 / 3}
    with pytest.raises(ValueError):
        ranking_metrics(['a'], [])


def test_nearest_rank_latency_percentile():
    assert percentile(list(range(1, 101)), .95) == 95
    assert percentile([9, 1, 4], .5) == 4
    with pytest.raises(ValueError):
        percentile([], .95)


def test_labels_must_reference_existing_passages_and_unique_queries():
    query = {'id': 'q1', 'query': 'question', 'relevant': ['0:0']}
    validate_labels({'queries': [query]}, [{'alias': '0:0'}])
    with pytest.raises(ValueError):
        validate_labels({'queries': [query]}, [])
    with pytest.raises(ValueError):
        validate_labels({'queries': [query, query]}, [{'alias': '0:0'}])
