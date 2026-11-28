"""Native sentence request preparation and whitelisted receipt parsing."""
import hashlib
import json
import logging
from .schemas import schema_for
from .. import budget, llm, provider_safety, providers


def prepare(spec, task, system, prompt, limits=None):
    spec.require_contract()
    override=(budget.price_overrides() or {}).get('llm')
    if override is not None:
        from .. import model_rates
        if not isinstance(override,model_rates.Rates):
            from dataclasses import replace
            spec=replace(spec,price=providers.PriceSpec('request-local-override',str(override[0]),str(override[1])))
    limits=limits or (budget.current().limits if budget.current() else budget.Limits())
    cap=min(limits.max_output_tokens,budget.TASK_OUTPUT_CAPS.get(task,16384))
    schema=schema_for(task)
    body={'model':spec.model}
    if spec.provider=='anthropic':
        body.update(max_tokens=cap, system=system, messages=[{'role':'user','content':prompt}])
        if spec.model=='claude-haiku-5-5':
            body.update(thinking={'type':'disabled'},output_config={'effort':'low'})
        if schema:
            body.setdefault('output_config',{})['format']={'type':'json_schema','schema':schema}
    elif spec.provider=='google':
        body={'systemInstruction':{'parts':[{'text':system}]}, 'contents':[{'role':'user','parts':[{'text':prompt}]}],
              'generationConfig':{'maxOutputTokens':cap,'thinkingConfig':{'thinkingLevel':'minimal'},'responseMimeType':'application/json'}}
        if schema:
            body['generationConfig']['responseJsonSchema']=schema
    elif spec.provider in {'openai','upstage'}:
        body.update(messages=[{'role':'system','content':system},{'role':'user','content':prompt}],reasoning_effort='none')
        body['max_completion_tokens' if spec.provider=='openai' else 'max_tokens']=cap
        if schema:
            # Upstage's exact schema mode is pending: JSON instruction + final local validation.
            body['response_format']=({'type':'json_schema','json_schema':{'name':task,'strict':True,'schema':schema}}
                                     if spec.provider=='openai' else {'type':'json_object'})
    else:
        raise providers.ProviderError('unsupported_provider')
    encoded=json.dumps(body,ensure_ascii=False).encode()
    # The accepted v1 default assumptions and quote amounts are grandfathered by design decision.
    bound=spec.token_bound.bound([system,prompt] if spec.provider=='anthropic' else encoded)
    schema_hash=hashlib.sha256(json.dumps(schema,sort_keys=True).encode()).hexdigest() if schema else ''
    return providers.PreparedRequest(spec,task,encoded,cap,bound,schema_hash)


def parse(provider, body):
    usage=None
    types=[]
    try:
        if provider=='anthropic':
            usage=provider_safety.usage(body.get('usage'))
            finish=body.get('stop_reason')
            blocks=body['content']
            types=sorted({b.get('type') if b.get('type') in {'thinking','redacted_thinking','tool_use','server_tool_use'} else 'other'
                          for b in blocks if b.get('type')!='text'})
            text='\n'.join(b['text'] for b in blocks if b.get('type')=='text')
            complete=finish in {'end_turn','stop_sequence'}
        elif provider=='google':
            source=body.get('usageMetadata',{})
            usage={}
            if type(source.get('promptTokenCount')) is int:
                usage['input_tokens']=source['promptTokenCount']
            # candidatesTokenCount excludes thoughtsTokenCount. Never subtract thinking usage.
            if (type(source.get('candidatesTokenCount')) is int and source['candidatesTokenCount']>=0 and
                type(source.get('thoughtsTokenCount')) is int and source['thoughtsTokenCount']>=0):
                usage['output_tokens']=source['candidatesTokenCount']+source['thoughtsTokenCount']
            elif (type(source.get('totalTokenCount')) is int and type(source.get('promptTokenCount')) is int and
                  source['totalTokenCount']>=source['promptTokenCount']>=0):
                usage['output_tokens']=source['totalTokenCount']-source['promptTokenCount']
            usage=provider_safety.usage(usage)
            row=body['candidates'][0]
            finish=row.get('finishReason')
            text='\n'.join(p['text'] for p in row.get('content',{}).get('parts',[]) if 'text' in p and not p.get('thought'))
            complete=finish=='STOP'
        else:
            source=provider_safety.usage(body.get('usage')) or {}
            usage={k:v for k,v in (('input_tokens',source.get('prompt_tokens')),('output_tokens',source.get('completion_tokens'))) if v is not None}
            row=body['choices'][0]
            finish=row.get('finish_reason')
            text=row.get('message',{}).get('content') or ''
            complete=finish=='stop' and not row.get('message',{}).get('refusal')
        # Preserve paid usage even when the content is rejected.
        budget.record_usage(usage)
        safe_finish=finish if finish in {'end_turn','stop_sequence','max_tokens','STOP','MAX_TOKENS','stop','length','content_filter','refusal'} else 'other'
        logging.getLogger(__name__).info('model_response',extra={'provider':provider,'stop_reason':safe_finish,'non_text_block_types':types})
        if finish in {'max_tokens','MAX_TOKENS','length'}:
            raise llm.LLMError('provider_output_truncated')
        if not complete or not isinstance(text,str) or not text.strip():
            raise llm.LLMError('provider_response_invalid')
        return text, usage, safe_finish, types
    except (budget.BudgetExceeded,llm.LLMError):
        raise
    except (ValueError,TypeError,KeyError,IndexError,AttributeError):
        raise llm.LLMError('provider_response_invalid') from None


class Transport:
    def __init__(self,spec,credentials,anthropic_open=None):
        self.spec,self.credentials,self.anthropic_open=spec,credentials,anthropic_open

    def prepare(self,task,system,prompt,model):
        return prepare(self.spec,task,system,prompt)

    def send(self,request,timeout):
        from .. import provider_http
        try:
            raw=provider_http.send(request,self.credentials.key_for(self.spec.provider),timeout=timeout,anthropic_open=self.anthropic_open)
            text,_,_,_=parse(self.spec.provider,raw)
            return provider_safety.redact(text,self.credentials.secrets())
        except (budget.BudgetExceeded,llm.LLMError,providers.ProviderError):
            raise
        except Exception:
            raise llm.LLMError('provider_response_invalid') from None

    def __call__(self,task,system,prompt,model,timeout):
        return self.send(self.prepare(task,system,prompt,model),timeout)
