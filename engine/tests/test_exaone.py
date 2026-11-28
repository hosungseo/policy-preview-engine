"""Excluded EXAONE settings cannot reactivate a shipped client or server."""
import pytest
from pp import llm,providers

@pytest.mark.parametrize('setting',[{}, {'PP_EXAONE_LOCAL_ONLY':'1'}, {'EXAONE_API_KEY':'offline-fixture'},
 {'PP_EXAONE_LOCAL_ONLY':'1','EXAONE_API_KEY':'offline-fixture'}, {'PP_EXAONE_MAX_TOKENS':'16384'}, {'PP_EXAONE_THINKING':'0'}])
def test_exaone_is_excluded_even_with_legacy_optins(setting,monkeypatch):
    monkeypatch.setenv('PP_LLM_PROVIDER','exaone')
    for key,value in setting.items():monkeypatch.setenv(key,value)
    with pytest.raises(providers.ProviderError,match='unsupported_provider'):
        llm.complete_json('react','system','공개 가상 문안',model='k-exaone_v2.5',retries=0)
    assert not hasattr(llm,'_exaone') and not hasattr(llm,'_http') and not hasattr(llm,'_cli')
