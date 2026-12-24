from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from backend.app import create_app,Settings
from backend.db.contracts import SaveRequest
from backend.test_mysql import notebook


def test_missing_database_is_an_explicit_error_not_a_local_or_mock_success(monkeypatch):
    monkeypatch.setattr('backend.app.database_url',lambda:None)
    with TestClient(create_app(Settings())) as client:
        response=client.get('/api/archive')
        assert response.status_code==503
        assert 'DATABASE_URL' in response.json()['error']
        assert 'notebook' not in response.json()

@pytest.mark.parametrize('field,value',[('topics',[None]),('practice',{'pending':None}),('github',{'repo':'x','files':[None]}),('task',{'kind':'arithmetic'})])
def test_invalid_nested_data_is_rejected_before_a_database_write(field,value):
    book=notebook();book['current'][field]=value
    with pytest.raises(ValidationError):
        SaveRequest(revision=0,operationId='bad',notebook=book)
