"""Closure regressions: legacy entries inherit fixed destinations and paid boundaries."""
import json
import os
import socket
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from pp import api,budget,jev,llm,mcp_setup,monthly,providers,service
from pp.provider_adapters import sentence,native_decision

PII='문의 citizen@example.com 국민은행 110-123-456789 차량 12가3456 세종로 1번지 201호'

@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    for key in list(os.environ):
        if key.startswith(('PP_','UPSTAGE_')) or key.endswith('API_KEY'):monkeypatch.delenv(key,raising=False)
    monkeypatch.setenv('PP_DATA_DIR',str(tmp_path/'data'))
    monkeypatch.setattr(socket.socket,'connect',lambda *a,**k:pytest.fail('network forbidden'))
    monkeypatch.setattr(llm.time,'sleep',lambda _:None)


@pytest.mark.parametrize('provider',['exaone','openai','deepseek','cli'])
def test_legacy_sentence_excluded_provider_refused_before_dispatch(provider,monkeypatch):
    monkeypatch.setenv('PP_LLM_PROVIDER',provider)
    monkeypatch.setenv('PP_LLM_BASE_URL','https://api.deepseek.com/v1')
    with pytest.raises(providers.ProviderError):llm.complete_json('react','system',PII,model='deepseek-chat',retries=0)


@pytest.mark.parametrize('base',['https://untrusted.example/v1','https://api.upstage.ai.evil.example/v1'])
def test_legacy_upstage_never_sends_bearer_to_custom_origin(base,monkeypatch):
    monkeypatch.setenv('PP_JEV_PROVIDER','upstage');monkeypatch.setenv('UPSTAGE_BASE_URL',base)
    monkeypatch.setenv('UPSTAGE_API_KEY','offline-credential-fixture')
    with pytest.raises(providers.ProviderError,match='unsupported_endpoint'):
        jev.evaluate({'policy':PII},{'q':{'type':'choice','criteria':{'a':'찬성','b':'반대'}}},retries=0)


def test_shared_preparation_masks_both_roles_and_all_stages():
    selected=providers.resolve_config({})
    for task in ('react','review_lens','survey_design','summary','law_judge'):
        request=sentence.prepare(selected.sentence,task,PII,PII)
        for raw in ('citizen@example.com','110-123-456789','12가3456','1번지 201호'):assert raw not in request.body.decode()
    request=native_decision.prepare(selected.decision,{'policy':PII},{'q':{'type':'choice','criteria':{'a':PII}}})
    assert 'citizen@example.com' not in request.body.decode()


def test_http_real_direct_start_requires_plan_before_reservation(monkeypatch):
    from pp.jobs import Jobs
    jobs=Jobs()
    try:
        with TestClient(api.create_app(jobs)) as client:
            response=client.post('/runs',json={'policy_text':'공개 가상 교통 정책안입니다.','sample':1})
        assert response.status_code==400 and '견적' in response.text
        assert not jobs._runs and not list((Path(os.environ['PP_DATA_DIR'])/'ledger/runs').glob('*.json'))
    finally:jobs.close()


def test_deep_budget_reserves_before_dispatch_and_refuses_exhausted_month(monkeypatch):
    monkeypatch.setenv('PP_MONTHLY_CAP_KRW','1')
    with pytest.raises(mcp_setup.SetupError,match='상한'):
        with budget.Budget(budget.Limits(max_cost_usd=.01),account_deep=True).scope():
            pytest.fail('deep work started before monthly reservation')


def test_deep_budget_case_cap_is_enforced():
    with pytest.raises(mcp_setup.SetupError) as err:
        with budget.Budget(budget.Limits(max_cost_usd=10),account_deep=True).scope():pytest.fail('case cap bypass')
    assert err.value.code=='case_cap_reached'


def test_paid_legacy_clients_require_reserved_budget(monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY','offline-fixture')
    with pytest.raises(mcp_setup.SetupError) as err:
        llm.complete_json('summary','system','공개 가상 문안입니다.',model='claude-haiku-5-5',retries=0)
    assert err.value.code=='estimate_required'


def test_ppservice_paid_stays_off_even_with_operator_flag_without_consent(monkeypatch):
    from ppservice import paid
    for enabled in ('','1'):
        monkeypatch.setenv('PP_SERVICE_PAID',enabled)
        with pytest.raises(mcp_setup.SetupError):paid.require()


@pytest.mark.parametrize('kind',['review','law_check'])
@pytest.mark.parametrize('decision,region',[('openai','global'),('upstage','kr'),('upstage','global'),('typesafe','global')])
def test_review_plan_ignores_unrelated_pending_decision(monkeypatch,kind,decision,region):
    from pp.jobs import Jobs
    from test_egm_mock_e2e import PUBLIC
    monkeypatch.setenv('PP_DECISION_PROVIDER',decision)
    monkeypatch.setenv('PP_UPSTAGE_REGION',region)
    monkeypatch.setenv('PP_EGM_LAWCHECK','1')
    jobs=Jobs()
    try:assert jobs.estimate('가상 공개 접수 안내입니다.',kind=kind,public_check=PUBLIC)['plan_id']
    finally:jobs.close()


def test_explicit_typesafe_without_key_refuses_estimate(monkeypatch):
    from pp import numbers
    monkeypatch.setenv('PP_DECISION_PROVIDER','typesafe')
    with pytest.raises(mcp_setup.SetupError) as err:numbers.enabled(service.Credentials())
    assert err.value.code=='missing_typesafe_key'


def test_global_optin_action_never_claims_korean_region():
    from pp import mcp_copy
    assert '한국 리전' not in str(mcp_copy.EGM_ERRORS['model_opt_in_required'])
    assert '한국 리전' not in mcp_copy.ERRORS['model_opt_in_required'].text()


def test_local_evaluator_does_not_rewrite_legacy_provider(monkeypatch):
    from ppservice import jobs,settings
    monkeypatch.setenv('PP_DECISION_PROVIDER','local')
    monkeypatch.setenv('PP_JEV_URL','http://127.0.0.1:9911/v1/systemone')
    jobs.default_evaluate(settings.load())
    assert 'PP_JEV_PROVIDER' not in os.environ
    assert providers.resolve_config().decision.provider=='local'


def test_verified_web_profile_preserves_role_statuses(monkeypatch):
    from ppservice import profile
    monkeypatch.setenv('PP_SENTENCE_PROVIDER','anthropic')
    got=profile.current()
    assert got['sentence']['probe_status']=='probe-verified (2026-11-28)'
    assert got['decision']['probe_status']=='probe-verified (2026-11-28)'
    assert got.get('probe_status')!='probe pending'


def test_survey_state_masks_before_custom_evaluator():
    from ppservice.survey.run import state_for
    state=state_for('main',{'policy_text':PII,'title':PII,'question':PII},
                    {'profile':'이름: 김가상\n'+PII})
    assert 'citizen@example.com' not in json.dumps(state)
    assert '김가상' not in json.dumps(state,ensure_ascii=False)


@pytest.mark.parametrize('path',['/api/question-design','/api/surveys/s_123/runs','/api/runs/r_123/retry','/api/runs/r_123/deep'])
@pytest.mark.parametrize('enabled',['','1'])
def test_web_paid_endpoints_are_disabled_before_queue_or_dispatch(path,enabled,tmp_path,monkeypatch):
    from ppservice.app import create_app
    from ppservice.settings import load
    monkeypatch.setenv('PP_SERVICE_DATA',str(tmp_path/'service'))
    monkeypatch.setenv('PP_SERVICE_PAID',enabled)
    app=create_app(load(),start_workers=False)
    with TestClient(app) as client:
        response=client.post(path,json={'policy_text':PII})
    assert response.status_code==409
    assert response.json()['error']['error_code'] in {'feature_disabled','estimate_required'}
    assert not app.state.db.all('SELECT * FROM spend')


def test_deep_pipeline_requires_stored_consent_and_masks_before_title(persona_db,tmp_path,monkeypatch):
    from pp import pipeline,research_plans
    policy=tmp_path/'policy.json'
    policy.write_text(json.dumps({'id':'public','title':PII,'kind':'가상','text':'공개 가상 접수 안내. '+PII}))
    job=pipeline.Run(policy,run_dir=tmp_path/'run',limits=budget.Limits(max_cost_usd=.1))
    assert 'citizen@example.com' not in json.dumps(job.policy)
    assert 'citizen@example.com' not in (job.dir/'policy.json').read_text()
    called=[]
    def fake(*args):
        assert budget.current().monthly_reserved
        assert monthly.status()['this_month']['reserved_krw']==160
        called.append(True)
        with budget.attempt('llm:react',['masked']):
            budget.record_usage({'input_tokens':10,'output_tokens':1})
    monkeypatch.setattr(job,'_run',fake)
    with pytest.raises(mcp_setup.SetupError):job.run()
    assert not called
    quote=job.run(estimate_only=True)
    assert quote['reservation_usd']==.1
    assert {row['role'] for row in quote['recipients']}=={'sentence','decision'}
    assert all(row['payload'] and row['label'] for row in quote['recipients'])
    assert 'citizen@example.com' not in json.dumps(quote)
    with budget.use_prices({'llm':(.1,.5)}):job.run(plan_id=quote['plan_id'])
    assert len(called)==1
    assert monthly.status()['this_month']['reserved_krw']==0
    with pytest.raises(mcp_setup.SetupError):job.run(plan_id=quote['plan_id'])
    assert len(called)==1


@pytest.mark.parametrize('text',['발표 전 내부 초안','선거 후보 지지도'])
def test_deep_private_or_election_notice_rejected_before_workspace(text,persona_db,tmp_path):
    from pp import pipeline
    policy=tmp_path/'policy.json'
    policy.write_text(json.dumps({'id':'public','title':'공개','kind':'가상','text':text}))
    with pytest.raises(mcp_setup.SetupError):pipeline.Run(policy,run_dir=tmp_path/'run')
    assert not (tmp_path/'run').exists()


def test_http_header_credentials_bind_estimate_and_planned_execution(persona_db,monkeypatch):
    from pp.jobs import Jobs
    from test_public_interfaces import wait_job
    monkeypatch.setenv('PP_DECISION_PROVIDER','typesafe')
    captured=[]
    def fake(text,**kwargs):
        keys=kwargs['credentials']
        captured.append((keys.anthropic,keys.typesafe))
        assert budget.current().monthly_reserved
        return {'budget':budget.current().snapshot(),'warnings':[]}
    monkeypatch.setattr(service,'_run_policy',fake)
    headers={'X-Anthropic-Api-Key':'header-anthropic-fixture','X-Typesafe-Api-Key':'header-typesafe-fixture'}
    jobs=Jobs()
    with TestClient(api.create_app(jobs)) as client:
        quote=client.post('/estimate',json={'policy_text':'공개 가상 교통 지원 안내입니다.','sample':1},headers=headers)
        assert quote.status_code==200,quote.text
        wrong=client.post('/runs',json={'plan_id':quote.json()['plan_id'],'sample':2},headers=headers)
        assert wrong.status_code==400 and not captured
        response=client.post('/runs',json={'plan_id':quote.json()['plan_id']},headers=headers)
        assert response.status_code==202,response.text
        state=wait_job(lambda rid:client.get('/runs/'+rid).json(),response.json()['id'])
        assert state['status']=='completed',state
        again=client.post('/runs',json={'plan_id':quote.json()['plan_id']},headers=headers)
        assert again.json()['id']==response.json()['id']
    assert captured==[('header-anthropic-fixture','header-typesafe-fixture')]


@pytest.mark.parametrize('text',[PII,'발표 전 내부 초안으로 교통 지원 내용을 검토합니다.'])
def test_web_intake_rejects_personal_or_private_notice(text,tmp_path,monkeypatch):
    from ppservice.app import create_app
    from ppservice.settings import load
    monkeypatch.setenv('PP_LLM_PROVIDER','mock')
    monkeypatch.setenv('PP_JEV_PROVIDER','mock')
    monkeypatch.setenv('PP_SERVICE_DATA',str(tmp_path/'service'))
    monkeypatch.setenv('PP_DEMO_LOGIN','1')
    app=create_app(load(),start_workers=False)
    with TestClient(app) as client:
        response=client.post('/api/surveys',json={'title':'공개 가상 안내','policy_text':text},headers={'X-PP-Client':'web'})
    assert response.status_code==422,response.text
    assert not app.state.db.all('SELECT * FROM surveys')


@pytest.mark.parametrize('stage',['draft','review','state'])
def test_web_private_notice_rejected_before_model_stage(stage,monkeypatch):
    from ppservice.survey import design,run
    monkeypatch.setattr(llm,'complete_json',lambda *a,**k:pytest.fail('private provider dispatch'))
    with pytest.raises(mcp_setup.SetupError):
        if stage=='draft':design.draft('안내','발표 전 내부 검토 교통 지원 문안입니다.')
        elif stage=='review':design.review('발표 전 내부 검토 교통 지원 문안입니다.','지원 방안은 어떻습니까?',['찬성','반대'])
        else:run.state_for('main',{'policy_text':'발표 전 내부 검토 문안','title':'안내','question':'질문'},{'profile':'합성 인물'})


def test_legacy_http_helper_disables_redirects_and_environment_proxies(monkeypatch):
    import httpx
    from pp import net
    seen=[]
    def request(method,url,**kwargs):
        assert kwargs['follow_redirects'] is False
        assert kwargs['trust_env'] is False
        seen.append(url)
        return httpx.Response(307,headers={'location':'https://untrusted.example/'},content=b'')
    monkeypatch.setattr(httpx,'request',request)
    with pytest.raises(net.HTTPError):net.post('https://api.upstage.ai/v1/systemone',b'{}',headers={'Authorization':'fixture-bearer'})
    assert seen==['https://api.upstage.ai/v1/systemone']


def test_public_sources_have_no_internal_review_names_or_session_paths():
    import re
    root=Path(__file__).resolve().parents[2]
    paths=[root/'README.md']
    for folder in ('docs','engine/pp','engine/ppservice','web/src'):
        paths.extend(p for p in (root/folder).rglob('*') if p.suffix in {'.md','.py','.ts','.tsx'})
    forbidden=re.compile(r'gemini\.md|grok\.md|Orca|orca_session_id:|/Users/|plugin://|조정자 제공')
    assert not [str(path.relative_to(root)) for path in paths if forbidden.search(path.read_text())]


def test_shared_boundary_strips_synthetic_names_from_biography_lines():
    selected=providers.resolve_config({})
    profile='이름: 김가상\n김가상 씨는 동네 버스를 이용합니다.'
    request=sentence.prepare(selected.sentence,'react','system',profile)
    assert '김가상' not in request.body.decode()
    request=native_decision.prepare(selected.decision,{'person':profile},{'q':{'type':'noul'}})
    assert '김가상' not in request.body.decode()


def test_public_cli_requires_prior_plan_before_paid_dispatch(tmp_path,monkeypatch,capsys):
    from pp import cli
    policy=tmp_path/'notice.md'
    policy.write_text('공개된 가상 교통 지원 안내입니다.')
    calls=[]
    monkeypatch.setattr(service,'run_policy',lambda *a,**k:calls.append(True) or {})
    assert cli.main(['run',str(policy),'--sample','1'])==2
    assert not calls
    assert 'plan_id' in capsys.readouterr().err


def test_public_cli_plan_binds_conditions_and_is_single_use(tmp_path,monkeypatch,capsys):
    from pp import cli
    policy=tmp_path/'notice.md'
    policy.write_text('공개된 가상 교통 지원 안내입니다.')
    assert cli.main(['estimate',str(policy),'--sample','1'])==0
    plan=json.loads(capsys.readouterr().out)
    assert plan['reservation_krw']==16000
    assert plan['cap_check']['month']['cap']==50000
    calls=[]
    def fake(*a,**kwargs):
        assert kwargs['reservation'].handle and not kwargs['reservation'].handle.closed
        calls.append(True)
        return {'completed':True}
    monkeypatch.setattr(service,'run_policy',fake)
    args=['run',str(policy),'--sample','2','--plan-id',plan['plan_id']]
    assert cli.main(args)==2 and not calls
    args[args.index('--sample')+1]='1'
    assert cli.main(args)==0 and calls==[True]
    assert cli.main(args)==2 and calls==[True]
