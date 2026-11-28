"""Regression for the live grammar compiler rejecting null in a typed enum."""
import pytest
from pp.provider_adapters.schemas import schema_for


def test_review_code_uses_typed_union_branches():
    code=schema_for('review_lens')['properties']['findings']['items']['properties']['code']
    assert code=={'anyOf':[{'type':'string','enum':['B1','B2','B3','B4','B5']},{'type':'null'}]}


@pytest.mark.parametrize('value',[None,'B1','B5'])
def test_review_code_union_preserves_valid_codes(value):
    from jsonschema import validate
    code=schema_for('review_lens')['properties']['findings']['items']['properties']['code']
    validate(value,code)


@pytest.mark.parametrize('value',['B6',False,1,''])
def test_review_code_union_rejects_invalid_codes(value):
    from jsonschema import validate,ValidationError
    code=schema_for('review_lens')['properties']['findings']['items']['properties']['code']
    with pytest.raises(ValidationError):validate(value,code)


def test_anthropic_review_probe_status_reaches_setup(monkeypatch,tmp_path):
    from pp import providers,mcp_setup
    monkeypatch.setenv('PP_DATA_DIR',str(tmp_path))
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','anthropic')
    monkeypatch.delenv('PP_LLM_PROVIDER',raising=False)
    spec=providers.resolve_config({'PP_SENTENCE_PROVIDER':'anthropic'}).sentence
    assert spec.probe_status=='probe-verified (2026-11-28)'
    assert mcp_setup.check_setup()['roles']['sentence']['probe_status']==spec.probe_status
