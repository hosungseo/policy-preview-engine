"""Exercise the public consent protocol in end-to-end adapter tests."""
from pp import mcp_setup


def start_http(client, *, json, headers=None):
    quote = client.post('/estimate', json=json, headers=headers)
    if quote.status_code != 200:
        return quote
    return client.post('/runs', json={'plan_id': quote.json()['plan_id']}, headers=headers)


def start_jobs(jobs, *args, **kwargs):
    if mcp_setup.mock_mode():
        return jobs.start(*args, **kwargs)
    quote = jobs.estimate(*args, **kwargs)
    return jobs.start_planned(plan_id=quote['plan_id'])


def fake_provider_http(monkeypatch, fake):
    """Keep legacy wire fixtures while testing the fixed-origin native transport."""
    from pp import provider_http, net, llm
    def request(url, body, headers, timeout, *, local=False):
        legacy_headers = {key.title(): value for key, value in headers.items()}
        try:
            out = fake(url, body, headers=legacy_headers, timeout=timeout)
        except net.HTTPError as exc:
            code = 'model_opt_in_required' if exc.error_code == 'model_opt_in_required' else f'provider_http_{exc.code}'
            raise llm.LLMError(code) from None
        except net.NetError:
            raise llm.LLMError('provider_connection_failed') from None
        return out.encode() if isinstance(out, str) else out
    monkeypatch.setattr(provider_http, '_request', request)


def start_cli(argv):
    from contextlib import redirect_stdout
    from io import StringIO
    import json
    from pp import cli
    if mcp_setup.mock_mode() or '--plan-id' in argv:
        return cli.main(argv)
    args=list(argv)
    if '--out' in args:
        index=args.index('--out')
        del args[index:index+2]
    output=StringIO()
    with redirect_stdout(output):
        status=cli.main(['estimate',*args[1:]])
    if status:
        return status
    return cli.main([*argv,'--plan-id',json.loads(output.getvalue())['plan_id']])
