"""Real orchestration + provider wire parsers + monthly ledger, all HTTP replaced offline."""
import json
import os
import socket
import pytest
from pp import budget,service,providers,provider_http,llm,jev,mcp_setup,monthly,law_mcp,law_mcp_stub
from pp.jobs import Jobs
from test_egm_p3 import finding,wait,POLICY
from test_egm_mock_e2e import PUBLIC


@pytest.fixture
def fake_vendors(persona_db,tmp_path,monkeypatch):
    for key in list(os.environ):
        if key.startswith('PP_') and key not in {'PP_PERSONA_DB','PP_DATA_DIR'} or key.endswith('API_KEY'):
            monkeypatch.delenv(key,raising=False)
    monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
    monkeypatch.setenv('PP_PERSONA_SOURCE','external')
    for name in ('ANTHROPIC_API_KEY','OPENAI_API_KEY','GEMINI_API_KEY','UPSTAGE_API_KEY'):
        monkeypatch.setenv(name,'fixture-'+name)
    monkeypatch.setattr(socket.socket,'connect',lambda *a,**k:pytest.fail('network forbidden'))
    monkeypatch.setattr(llm.time,'sleep',lambda _:None)
    monkeypatch.setattr(jev._limiter,'wait',lambda:None)
    events=[]
    def send(request,key,**kwargs):
        ledger=budget.current()
        assert ledger is not None and ledger.entries[-1]['reserved_usd']==request.reservation
        assert '010-1234-5678' not in request.body.decode()
        assert not key or key not in request.body.decode()
        events.append(request)
        body=json.loads(request.body)
        if request.spec.role=='decision':
            return dict(model=request.spec.model,answers={qid:jev._mock_answer(q,42) for qid,q in body['questions'].items()},usage={'input_tokens':100})
        if request.spec.provider=='anthropic':
            system,prompt=body['system'],body['messages'][0]['content']
        elif request.spec.provider=='google':
            system,prompt=body['systemInstruction']['parts'][0]['text'],body['contents'][0]['parts'][0]['text']
        else:
            system,prompt=body['messages'][0]['content'],body['messages'][1]['content']
        if request.task=='review_lens':
            content=json.dumps({'findings':[finding()]},ensure_ascii=False)
        elif request.task=='law_extract':
            content=json.dumps(law_mcp_stub.extract(prompt),ensure_ascii=False)
        elif request.task=='law_judge':
            content=json.dumps(law_mcp_stub.judge(prompt),ensure_ascii=False)
        else:
            content=llm._mock(request.task,system,prompt)
        if request.spec.provider=='anthropic':
            return {'stop_reason':'end_turn','content':[{'type':'text','text':content}],'usage':{'input_tokens':100,'output_tokens':20}}
        if request.spec.provider=='google':
            return {'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':content}]}}],
                    'usageMetadata':{'promptTokenCount':100,'candidatesTokenCount':15,'thoughtsTokenCount':5}}
        return {'choices':[{'finish_reason':'stop','message':{'content':content}}],'usage':{'prompt_tokens':100,'completion_tokens':20}}
    monkeypatch.setattr(provider_http,'send',send)
    return events


@pytest.mark.parametrize('sentence',['anthropic','openai','google','upstage'])
@pytest.mark.parametrize('decision',['typesafe','openai','google','upstage','upstage-flash','local','none'])
def test_role_matrix_and_none_through_public_paid_path(fake_vendors,monkeypatch,sentence,decision,tmp_path):
    monkeypatch.setenv('PP_SENTENCE_PROVIDER',sentence)
    monkeypatch.setenv('PP_DECISION_PROVIDER','upstage' if decision=='upstage-flash' else decision)
    if decision=='upstage-flash':monkeypatch.setenv('PP_DECISION_MODEL','solar-decide-flash')
    if decision=='typesafe':
        monkeypatch.setenv('TYPESAFE_API_KEY','fixture-typesafe')
    if decision=='local':
        monkeypatch.setenv('PP_JEV_URL','http://127.0.0.1:9911/v1/systemone')
    if decision in {'openai','google'}:
        with pytest.raises(providers.ProviderError,match='provider_contract_pending'):
            service.run_policy('교통비를 지원하는 가상 공개 정책안입니다.',sample=3,decision_sample=5)
        assert not fake_vendors and not (tmp_path/'data'/'ledger').exists()
        return
    result=service.run_policy('교통비를 지원하는 가상 공개 정책안입니다.',sample=3,decision_sample=5,
                              limits=budget.Limits(max_retries=0,max_cost_usd=.5))
    assert result['execution_inputs']['models']['provider']==sentence
    assert result['execution_inputs']['models']['model']==providers.resolve_config().sentence.model
    assert result['budget']['cost_status']=='known'
    assert result['budget']['cost_usd']>0
    assert any(r.spec.provider==sentence and r.spec.role=='sentence' for r in fake_vendors)
    distribution=[r for r in fake_vendors if r.spec.role=='decision' and r.task=='decision']
    if decision!='none':
        assert len(distribution)>=5 and any(r.spec.provider==('upstage' if decision=='upstage-flash' else decision) for r in distribution)
    assert monthly.status()['this_month']['reserved_krw']==0
    assert monthly.status()['this_month']['settled_krw']>0
    assert 'fixture-' not in json.dumps(result,ensure_ascii=False)


@pytest.mark.parametrize('vendor',['anthropic','openai','google','upstage'])
def test_each_sentence_core_loop_and_law_replay(fake_vendors,monkeypatch,tmp_path,vendor):
    monkeypatch.setenv('PP_SENTENCE_PROVIDER',vendor)
    monkeypatch.setenv('PP_DECISION_PROVIDER','none')
    monkeypatch.setenv('PP_EGM_LAWCHECK','1')
    original=law_mcp.Client
    monkeypatch.setattr(law_mcp,'Client',lambda text,**kw:original(text,replay=law_mcp_stub.Replay()))
    jobs=Jobs()
    try:
        quote=jobs.estimate(POLICY,kind='review',public_check=PUBLIC)
        first=wait(jobs,jobs.start_planned(plan_id=quote['plan_id']))
        assert first['full_pass'] and first['model']==providers.resolve_config().sentence.model
        count=len(fake_vendors)
        fixed=jobs.apply_fixes(first['id'],accept=[first['findings'][0]['number']])
        jobs.check_intent(fixed['id'])
        assert len(fake_vendors)==count
        quote2=jobs.estimate(kind='review',from_id=fixed['id'])
        second=wait(jobs,jobs.start_planned(plan_id=quote2['plan_id']))
        assert second['full_pass']
        from pathlib import Path
        text=(Path(__file__).parent/'fixtures/law_check/sample-input.md').read_text()
        lawquote=jobs.estimate(text,kind='law_check',public_check=PUBLIC)
        law=wait(jobs,jobs.start_planned(plan_id=lawquote['plan_id']))
        assert law['counts']['checked']==6
        monkeypatch.setenv('PP_SENTENCE_PROVIDER','google' if vendor!='google' else 'openai')
        saved=jobs.save_review(first['id'],path=str(tmp_path/'saved'))
        exported=json.loads(Path(next(p for p in saved['paths'] if p.endswith('.json'))).read_text())
        assert exported['recipients'] and all(r['provider'].lower()==vendor for r in exported['recipients'])
        assert monthly.status()['this_month']['reserved_krw']==0
    finally:
        jobs.close()


def test_global_snapshot_and_clarity_destinations_stay_separate(fake_vendors,monkeypatch):
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','upstage')
    monkeypatch.setenv('PP_SENTENCE_MODEL','solar-mini-4-260922')
    monkeypatch.setenv('PP_DECISION_PROVIDER','upstage')
    monkeypatch.setenv('PP_UPSTAGE_REGION','global')
    monkeypatch.setenv('TYPESAFE_API_KEY','fixture-typesafe')
    monkeypatch.setenv('PP_JEV_MODEL','solar-decide')
    result=service.run_policy('교통비를 지원하는 가상 공개 정책안입니다.',sample=3,decision_sample=5)
    assert result['clarity']['available']
    assert result['execution_inputs']['models']['provider']=='upstage'
    assert result['execution_inputs']['models']['clarity_model']=='jev-latest'
    assert any(r.spec.provider=='typesafe' for r in fake_vendors)
    assert all(r.spec.origin=='https://api.upstage.ai' for r in fake_vendors if r.spec.provider=='upstage')
    assert all(r.spec.model=='solar-mini-4-260922' for r in fake_vendors if r.spec.role=='sentence')
    assert any(row['provider']=='TypeSafe' and row['stage']=='clarity' for row in result['estimate']['recipients'])


def test_queued_review_uses_the_consented_provider_snapshot(fake_vendors,monkeypatch):
    import threading
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','upstage')
    original=provider_http.send
    entered,release=threading.Event(),threading.Event()
    def slow(request,*a,**kw):
        entered.set()
        assert release.wait(5)
        return original(request,*a,**kw)
    monkeypatch.setattr(provider_http,'send',slow)
    jobs=Jobs()
    try:
        quote=jobs.estimate(POLICY,kind='review',public_check=PUBLIC)
        started=jobs.start_planned(plan_id=quote['plan_id'])
        assert entered.wait(5)
        monkeypatch.setenv('PP_SENTENCE_PROVIDER','openai')
        release.set()
        result=wait(jobs,started)
        assert result['full_pass']
        assert all(r.spec.provider=='upstage' for r in fake_vendors)
    finally:
        release.set();jobs.close()


def test_queued_mock_stays_keyless_after_paid_environment_change(tmp_path,monkeypatch):
    import threading,time
    monkeypatch.setenv('PP_DATA_DIR',str(tmp_path/'data'))
    monkeypatch.setenv('PP_LLM_PROVIDER','mock')
    monkeypatch.setattr(provider_http,'send',lambda *a,**kw:pytest.fail('free run must never dispatch'))
    monkeypatch.setattr(service,'_api_transport',lambda *a,**kw:pytest.fail('free run must not prepare paid transport'))
    release=threading.Event()
    jobs=Jobs()
    try:
        blocker=jobs._pool.submit(lambda:release.wait(5))
        quote=jobs.estimate(POLICY,kind='review',public_check=PUBLIC)
        started=jobs.start_planned(plan_id=quote['plan_id'])
        monkeypatch.setenv('PP_LLM_PROVIDER','anthropic')
        monkeypatch.setenv('PP_SENTENCE_PROVIDER','excluded-fixture-vendor')
        monkeypatch.setenv('ANTHROPIC_API_KEY','fixture-key-must-not-be-read')
        release.set()
        deadline=time.monotonic()+5
        while jobs._runs[started['id']]['status'] not in {'completed','failed'} and time.monotonic()<deadline:
            threading.Event().wait(.005)
        state=jobs._runs[started['id']]
        assert state['status']=='completed',state
        assert state['result']['mode']=='mock'
        assert state['result']['budget']['cost_usd']==0
        assert not (tmp_path/'data'/'ledger').exists()
    finally:
        release.set();jobs.close()
