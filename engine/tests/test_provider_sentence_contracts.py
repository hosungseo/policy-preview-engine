"""Actual preparation and parsing, with fake responses and no paid API calls."""
import json
import pytest
from pp import providers, budget, service, llm
from pp.provider_adapters import sentence


@pytest.mark.parametrize('vendor', ['anthropic', 'openai', 'google', 'upstage'])
@pytest.mark.parametrize('task,cap', [('react',1024), ('review_lens',3000), ('law_extract',2000), ('law_judge',1000)])
def test_prepared_contract(vendor, task, cap):
    selected = providers.resolve_config({'PP_SENTENCE_PROVIDER':vendor}).sentence
    request = sentence.prepare(selected, task, 'system', 'prompt', budget.Limits())
    body=json.loads(request.body)
    assert request.output_cap==cap
    if vendor=='anthropic':
        assert body['thinking']=={'type':'disabled'}
        assert body['output_config']['effort']=='low'
        assert body['max_tokens']==cap
    elif vendor=='google':
        assert body['generationConfig']['maxOutputTokens']==cap
        assert body['generationConfig']['thinkingConfig']=={'thinkingLevel':'MINIMAL'}
    else:
        assert body['reasoning_effort']=='none'
        assert body['max_completion_tokens' if vendor=='openai' else 'max_tokens']==cap
    assert not {'temperature','top_p','top_k'} & body.keys()
    if task in {'react','review_lens'}:
        assert request.schema_hash
    assert request.reservation>0
    assert 'prompt' not in repr(request)
    assert 'prompt' not in json.dumps(request.receipt())


@pytest.mark.parametrize('vendor,body', [
    ('anthropic', {'stop_reason':'end_turn','content':[{'type':'text','text':'{"ok":true}'}], 'usage':{'input_tokens':20,'output_tokens':5}}),
    ('openai', {'choices':[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}], 'usage':{'prompt_tokens':20,'completion_tokens':5}}),
    ('upstage', {'choices':[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}], 'usage':{'prompt_tokens':20,'completion_tokens':5}}),
    ('google', {'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"ok":true}'}]}}], 'usageMetadata':{'promptTokenCount':20,'candidatesTokenCount':5,'thoughtsTokenCount':7}}),
])
def test_parsers_and_usage(vendor, body):
    text, usage, finish, types=sentence.parse(vendor, body)
    assert json.loads(text)=={'ok':True}
    assert usage=={'input_tokens':20,'output_tokens':12 if vendor=='google' else 5}


@pytest.mark.parametrize('vendor,body', [
    ('anthropic', {'stop_reason':'max_tokens','content':[{'type':'text','text':'{}'}]}),
    ('openai', {'choices':[{'finish_reason':'length','message':{'content':'{}'}}]}),
    ('google', {'candidates':[{'finishReason':'MAX_TOKENS','content':{'parts':[{'text':'{}'}]}}]}),
    ('upstage', {'choices':[{'finish_reason':'content_filter','message':{'content':'{}'}}]}),
])
def test_noncomplete_is_failure_even_parseable_json(vendor,body):
    with pytest.raises(llm.LLMError):
        sentence.parse(vendor,body)


def test_structured_schema_rejects_boolean_move_target():
    from pp.provider_adapters.schemas import schema_for
    schema=schema_for('review_lens')
    fixes=schema['properties']['findings']['items']['properties']['fix']['anyOf']
    move=next(f for f in fixes if f['properties']['op']['enum']==['move'])
    assert move['properties']['after']=={'type':'string'}


def test_new_vendor_prepared_bound_includes_schema_and_uses_margin():
    role=providers.resolve_config({'PP_SENTENCE_PROVIDER':'openai'}).sentence
    req=sentence.prepare(role,'review_lens','system','prompt',budget.Limits())
    assert req.input_bound==role.token_bound.bound(req.body)
    assert req.input_bound>len(req.body)+1024
    assert req.reservation==pytest.approx(float((req.input_bound*role.price.rates()[0]+3000*role.price.rates()[1])/1000000))


def test_verified_rest_fields_use_google_enum_and_upstage_strict_schema():
    google=sentence.prepare(providers.resolve_config({'PP_SENTENCE_PROVIDER':'google'}).sentence,'react','s','p')
    assert json.loads(google.body)['generationConfig']['thinkingConfig']['thinkingLevel']=='MINIMAL'
    upstage=sentence.prepare(providers.resolve_config({'PP_SENTENCE_PROVIDER':'upstage'}).sentence,'review_lens','s','p')
    format_=json.loads(upstage.body)['response_format']
    assert format_['type']=='json_schema'
    assert format_['json_schema']['strict'] is True
