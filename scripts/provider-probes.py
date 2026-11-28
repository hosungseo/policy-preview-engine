#!/usr/bin/env python3
"""M7: estimate by default. --run-approved is a separately authorized paid operation."""
import argparse
from copy import deepcopy
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from pp import mcp_setup,react,budget,providers,prompts,public_rules,law_check,llm,service,decision,provider_http,review_lenses
from pp.provider_adapters import sentence,native_decision

NOTICE='가상 접수 안내\n신청은 12월 1일까지 창구에서 받습니다.\n문의는 안내 창구에서 받습니다.'
PERSON=dict(name='이름 없는 집단 구성원',sex='여자',age=40,district='서울-가상지역',province='서울',
            occupation='사무원',education_level='고등학교',marital_status='미혼',family_type='혼자 거주',housing_type='아파트',
            persona='공개 시험을 위해 직접 만든 가상 인물입니다.')
QUESTIONS={key:dict(type='choice',criteria=dict(support='찬성',oppose='반대',unknown='모름'),instructions='이 가상 안내에 대한 입장은 무엇인가요?') for key in ('base','control','reversed')}
QUESTIONS['reversed']['criteria']=dict(reversed(list(QUESTIONS['reversed']['criteria'].items())))


def requests(vendor):
    law_check.verify_pin()
    selected=providers.resolve_config({'PP_SENTENCE_PROVIDER':vendor,'PP_DECISION_PROVIDER':'upstage' if vendor=='upstage' else 'none','PP_UPSTAGE_REGION':'kr'})
    system,prompt=prompts.review_lens('citizen','L001|가상 접수 안내\nL002|신청은 12월 1일까지 창구에서 받습니다.')
    jobs=[('react',prompts.REACT_SYSTEM+public_rules.SYSTEM_RULES,prompts.react_prompt(PERSON,NOTICE)),
          ('review_lens',system+public_rules.SYSTEM_RULES_REVIEW,prompt)]
    if vendor=='upstage':
        jobs.append(('law_extract',law_check.system('law_extract'),json.dumps({'notice':NOTICE},ensure_ascii=False)))
    jobs.append(('law_judge',law_check.system('law_judge'),json.dumps({'claim':{'text':'기한은 30일 이내입니다.'},'sources':[],'machine':{'node_found':False}},ensure_ascii=False)))
    items=[]
    for task,system,prompt in jobs:
        limits=budget.Limits(max_output_tokens=1000 if vendor=='anthropic' else 3000,max_retries=0)
        request=sentence.prepare(selected.sentence,task,system,prompt,limits)
        items.append((request,system,prompt))
    if vendor=='upstage':
        for i in range(4):
            model='solar-decide-flash' if i==3 else 'solar-decide'
            spec=providers.resolve_config({'PP_DECISION_PROVIDER':'upstage','PP_DECISION_MODEL':model,'PP_UPSTAGE_REGION':'kr'}).decision
            questions=deepcopy(QUESTIONS)
            if i==2:
                for q in questions.values():q['criteria']=dict(reversed(list(q['criteria'].items())))
            items.append((native_decision.prepare(spec,{'persona':PERSON['persona'],'policy':NOTICE},questions),'',''))
    return selected,items


def estimate(vendor):
    _,items=requests(vendor)
    total=sum(request.reservation for request,_,_ in items)
    upper=math.ceil(total*10000)/10000
    return dict(provider=vendor,status='실측 전(검증 안 됨)',calls=len(items),upper_usd=upper,
                reservation_krw=math.ceil(upper*1600),max_approved_usd=.05,
                input_policy='grandfathered byte assumption' if vendor=='anthropic' else 'full request bytes + 1024, times 1.5 assumption',
                token_4000_assumption_used=False,purpose='contract-only, not R4 or R6 quality validation',
                requests=[dict(**request.receipt(),output_cap=request.output_cap,upper_usd=request.reservation) for request,_,_ in items])


def run(vendor,output):
    quote=estimate(vendor)
    if quote['upper_usd']>.05:
        raise SystemExit('probe estimate exceeds $0.05; request a new approval')
    selected,items=requests(vendor)
    credentials=service.Credentials.from_env()
    credentials.require(resolved=selected)
    if vendor=='upstage':credentials.require('decision',selected)
    if mcp_setup.mock_mode():
        raise SystemExit('paid probe refuses mock mode; use estimate-only')
    results=[]
    error=None
    ledger=None
    previous=os.environ.get('PP_DATA_DIR')
    try:
        with TemporaryDirectory(prefix='pp-provider-probe-') as folder:
            os.environ['PP_DATA_DIR']=folder
            try:
                with providers.use_config(selected),service._paid_run('ask',{'limits':budget.Limits(max_calls=len(items),max_retries=0,max_output_tokens=3000,max_cost_usd=quote['upper_usd'])}) as ledger:
                    for request,_,_ in items:
                        with ledger.attempt('llm:'+request.task,[],prepared=request):
                            raw=provider_http.send(request,credentials.key_for(request.spec.provider),timeout=60)
                            if request.spec.role=='decision':
                                budget.record_usage(raw.get('usage'))
                                questions=json.loads(request.body)['questions']
                                decision.normalize(raw,questions,request.spec.provider,request.spec.model,credentials.secrets())
                            else:
                                text,_,finish,_=sentence.parse(request.spec.provider,raw)
                                value=llm.extract_json(text)
                                if request.task=='react':react.validate_grounded_reaction(value,PERSON)
                                if request.task=='review_lens':review_lenses.validate(value)
                                if request.task=='law_extract':law_check.validate_extract(value)
                                if request.task=='law_judge':law_check.validate_judge(value)
                            results.append(dict(model=request.spec.model,role=request.spec.role,task=request.task,status='format_valid'))
            except Exception as exc:
                error=mcp_setup.error_payload(exc if isinstance(exc,mcp_setup.SetupError) else mcp_setup.SetupError('model_call_failed'))
            report=dict(quote=quote,results=results,budget=ledger.snapshot() if ledger else {},paid_probe=True,error=error)
            Path(output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    finally:
        if previous is None:os.environ.pop('PP_DATA_DIR',None)
        else:os.environ['PP_DATA_DIR']=previous
    return error is None


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('provider',choices=['anthropic','upstage'])
    parser.add_argument('--run-approved',action='store_true')
    parser.add_argument('--output',default='provider-probe-result.json')
    args=parser.parse_args(argv)
    if args.run_approved:
        return 0 if run(args.provider,args.output) else 2
    else:
        print(json.dumps(estimate(args.provider),ensure_ascii=False,indent=2))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
