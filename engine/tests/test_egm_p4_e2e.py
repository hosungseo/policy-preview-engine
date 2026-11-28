"""P4 core path through a genuine offline stdio MCP server."""
import asyncio
import os
from pathlib import Path

from test_egm_mock_e2e import PUBLIC, call, connection, offline_env, review  # noqa: F401
from test_egm_p3 import real_fake, finding, wait  # noqa: F401

TEXT = ('가상 접수 안내입니다.\n접수는 창구에서 진행하고, 접수증을 받습니다.\n'
        '해당 서류를 제출합니다.\n문의는 안내 창구에서 받습니다.')


def test_p4_core_review_fix_intent_monthly_bypass_stdio(offline_env):
    proposals = {
        'structure': (1, '가상 접수 안내', dict(op='insert', after='L001', text='□ 방법')),
        'citizen': (2, '접수는 창구에서 진행하고, 접수증을 받습니다.',
                    dict(op='split', line='L002', parts=['접수는 창구에서 진행합니다.', '접수증을 받습니다.'])),
        'staff': (3, '해당 서류를 제출합니다.', dict(op='replace', line='L003', from_quote='해당 서류', to='신청 서류')),
    }
    payload = {}
    for lens, (line, quote, fix) in proposals.items():
        payload[lens] = dict(findings=[dict(severity='fix', code=None,
            spans=[dict(start=f'L{line:03d}', end=f'L{line:03d}', quote=quote)],
            problem='안내 순서를 확인하세요.', reason='문안에서 할 일을 찾기 쉽게 합니다.', fix=fix)])
    script = offline_env.read_text().replace('from pp.mcp import main\nmain()\n',
        'from pp import llm, mock\n'
        f'answers = {payload!r}\n'
        'def review_double(system, prompt):\n'
        '    assert "소관 부서가 가리키는 서류를 확인함" not in system + prompt\n'
        '    if "진행하고," not in prompt: return {"findings": []}\n'
        '    return next((v for k, v in answers.items() if "관점:" + k in prompt), {"findings": []})\n'
        'llm.MOCK["review_lens"] = review_double\n'
        'from pp.mcp import main\nmain()\n')
    offline_env.write_text(script)
    async def scenario():
        async with connection(offline_env) as session:
            first = await review(session, policy_text=TEXT, public_check=PUBLIC)
            statuses = {f['fix']['op']: f['fix_status'] for f in first['findings']}
            assert statuses == {'insert': 'ready', 'split': 'ready', 'replace': 'needs_staff'}
            ready = await call(session, 'apply_fixes', dict(review_id=first['id'], accept='ready_all'))
            assert ready['intent']['open_blocks'] == 0
            assert '□ 방법' in ready['text'] and '해당 서류' in ready['text']
            fixed = await call(session, 'apply_fixes', dict(review_id=first['id'], accept=[f['number'] for f in first['findings']]))
            assert '신청 서류' in fixed['text'] and fixed['intent']['open_blocks']
            await call(session, 'estimate', dict(kind='review', from_id=fixed['id']), code='intent_blocked')
            releases = [dict(item_id=i['item_id'], kind='dept_confirmed', reason='소관 부서가 가리키는 서류를 확인함')
                        for i in fixed['intent']['items'] if i['severity'] == 'block']
            checked = await call(session, 'check_intent', dict(from_id=fixed['id'], release=releases))
            assert checked['open_blocks'] == 0 and checked['released_blocks'] == len(releases)
            final = await review(session, from_id=fixed['id'])
            assert final['full_pass'] and not final['findings']
            assert '여기서 멈춰도 됩니다' in final['summary']['text']
            assert final['budget']['cost_usd'] == first['budget']['cost_usd'] == 0
            saved = await call(session, 'save_review', dict(id=first['case_id']))
            assert all(Path(p).exists() for p in saved['paths'])
        assert not (Path(os.environ['PP_DATA_DIR']) / 'ledger').exists()
    asyncio.run(scenario())


def test_p4_core_fake_anthropic_loop_settles_both_reviews(real_fake):
    from pp import case, monthly
    from pp.jobs import Jobs
    calls, responses = real_fake
    initial = [finding(spans=[dict(start='L001', end='L001', quote='가상 접수 안내입니다.')],
                       fix=dict(op='insert', after='L001', text='□ 방법')),
               finding(spans=[dict(start='L002', end='L002', quote=TEXT.splitlines()[1])],
                       fix=dict(op='split', line='L002', parts=['접수는 창구에서 진행합니다.', '접수증을 받습니다.'])),
               finding(spans=[dict(start='L003', end='L003', quote='해당 서류를 제출합니다.')],
                       fix=dict(op='replace', line='L003', from_quote='해당 서류', to='신청 서류'))]
    responses.extend([{'findings': initial}] + [{'findings': []}] * 9)
    jobs = Jobs()
    try:
        first = wait(jobs, jobs.start_planned(plan_id=jobs.estimate(TEXT, kind='review', public_check=PUBLIC)['plan_id']))
        fixed = jobs.apply_fixes(first['id'], accept=[f['number'] for f in first['findings']])
        assert fixed['intent']['open_blocks']
        assert monthly.status()['this_month']['settled_krw'] == 5
        jobs.check_intent(fixed['id'], release=[dict(item_id=i['item_id'], kind='dept_confirmed', reason='소관 부서가 가리키는 서류를 확인함')
                                              for i in fixed['intent']['items'] if i['severity'] == 'block'])
        final = wait(jobs, jobs.start_planned(plan_id=jobs.estimate(kind='review', from_id=fixed['id'])['plan_id']))
        index = case.load(first['case_id'])
        assert index['state']['stop'] == 'may_stop' and not index['pending_runs']
        assert index['cost'] == dict(settled_krw=10, reserved_krw=0)
        assert monthly.status()['this_month']['settled_krw'] == 10
        assert len(calls) == 10 and not jobs._run_locks
        assert not final['findings'] and final['full_pass']
        assert all('소관 부서가 가리키는 서류를 확인함' not in c['prompt'] + c['system'] for c in calls)
    finally:
        jobs.close()
