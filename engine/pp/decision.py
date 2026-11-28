"""Provider-independent stance math; refusals are failures, never 'unknown'."""
import math
from . import provider_safety, providers

STANCES=('support','oppose','unknown')
TIE_ORDER=('unknown','support','oppose')
TIE_POLICY='unknown-support-oppose/1'


class DecisionError(ValueError):
    def __init__(self):
        super().__init__('decision_incomplete')


def vector(values):
    if (not isinstance(values,dict) or set(values)!=set(STANCES) or
        any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1 for v in values.values()) or
        not .998<=sum(values.values())<=1.002):
        raise DecisionError()
    return {k:values[k]/sum(values.values()) for k in STANCES}


def choice(values):
    return max(TIE_ORDER,key=values.get)


def normalize(body,questions,provider,model,secrets=()):
    if not isinstance(body,dict) or not isinstance(body.get('answers'),dict) or set(body['answers'])!=set(questions):
        raise DecisionError()
    for key,question in questions.items():
        row=body['answers'][key]
        if not isinstance(row,dict) or row.get('type')!=question.get('type'):
            raise DecisionError()
        if question.get('type')=='choice':
            values=row.get('probabilities')
            criteria=set(question.get('criteria',{}))
            if (not isinstance(values,dict) or set(values)!=criteria or
                any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1 for v in values.values()) or
                not .998<=sum(values.values())<=1.002):
                raise DecisionError()
    clean=provider_safety.decision(body,questions,secrets)
    for key,row in clean['answers'].items():
        if questions[key].get('type')=='choice':
            values=row['probabilities'];total=sum(values.values())
            row['probabilities']={k:v/total for k,v in values.items()}
            row['choice']=choice(row['probabilities']) if set(values)==set(STANCES) else max(values,key=values.get)
    return {**clean,'model':model,'provider':provider,'adapter_version':providers.REVISION,
            'measurement_kind':'native_distribution','tie_policy':TIE_POLICY,'finish_status':'complete',
            'requested_n':len(questions),'completed_n':len(questions),'refused_n':0,'failed_n':0}


def from_logprobs(values):
    if set(values)!=set(STANCES) or any(type(v) not in (int,float) or not math.isfinite(v) for v in values.values()):
        raise DecisionError()
    maximum=max(values.values());exp={k:math.exp(v-maximum) for k,v in values.items()}
    return {k:v/sum(exp.values()) for k,v in exp.items()}


def from_word(text):
    mapped={'찬성':'support','반대':'oppose','모름':'unknown'}.get(text.strip())
    if mapped is None:
        raise DecisionError()
    return {k:float(k==mapped) for k in STANCES}
