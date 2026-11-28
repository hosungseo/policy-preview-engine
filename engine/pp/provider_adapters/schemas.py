"""Small structured-output schemas. Local business validators remain mandatory."""

def obj(fields):
    return {'type':'object', 'properties':fields, 'required':list(fields), 'additionalProperties':False}


def schema_for(task):
    text={'type':'string'}
    if task=='react':
        return obj(dict(support={'type':'integer','enum':[-2,-1,0,1,2]},
            impact={'type':'string','enum':['직접','간접','무관']}, trigger_quote=text, reason=text,
            concerns={'type':'array','items':text}, hopes={'type':'array','items':text}, suggestion=text,
            would_comment={'type':'boolean'}, channel=text))
    if task!='review_lens':
        return None
    fixes=[]
    for op, names in {'none':(), 'replace':('line','from_quote','to'), 'move':('from','to','after'),
                      'insert':('after','text'), 'split':('line','parts')}.items():
        fixes.append(obj({'op':{'type':'string','enum':[op]}, **{name:({'type':'array','items':text} if name=='parts' else text) for name in names}}))
    return obj({'findings':{'type':'array','items':obj(dict(
        severity={'type':'string','enum':['block','fix','nice']}, code={'anyOf':[{'type':'string','enum':['B1','B2','B3','B4','B5']},{'type':'null'}]},
        spans={'type':'array','items':obj(dict(start=text,end=text,quote=text))}, problem=text, reason=text, fix={'anyOf':fixes}))}})
