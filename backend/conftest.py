import pytest


@pytest.fixture(autouse=True)
def isolate_unbound_trace_exports(monkeypatch):
    # Model-only HTTP tests must never export diagnostics to the configured development DB.
    # Session-bound integration requests still bind their explicit test learner/store.
    monkeypatch.setattr('backend.trace_store.default_trace_store',lambda app:None)


@pytest.fixture(scope='session')
def chroma_test_directory(tmp_path_factory):
    return tmp_path_factory.mktemp('chroma-tests')


@pytest.fixture(autouse=True)
def isolate_chroma(monkeypatch, chroma_test_directory):
    # Never write test vectors into the learner's development index.
    monkeypatch.setenv('CHROMA_PATH', str(chroma_test_directory))
