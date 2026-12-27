"""One bounded read over logical fields. Never uses private state, column order or task IDs."""
import json,re,itertools,collections,hashlib
SELECT_N=64
def sha(x):return hashlib.sha256(x.encode()).hexdigest()
def logical(schema):
    tables={}
    for group in schema.casefold().split('|'):
        if ':' not in group:continue
        name,cols=map(str.strip,group.split(':',1))
        if not name.isidentifier() or name.startswith('sqlite_'):continue
        columns={s.strip() for s in cols.split(',') if s.strip().isidentifier() and not s.strip().endswith('_')}
        if columns:tables[name]=sorted(columns)
    return dict(sorted(tables.items()))
def probe_sql(tables):
    out=[]
    for n,(name,cols) in enumerate(tables.items()):
        c=','.join(f'x."{key}"' for key in cols)
        out.append(f'SELECT {n}, data FROM (SELECT json_array({c}) data FROM "{name}" x LIMIT {SELECT_N})')
    return ' UNION ALL '.join(out)
def token_set(s):return set(re.findall(r'[a-z0-9]+',s.casefold()))
def clean(x):return ' '.join(x.split())[:40] if isinstance(x,str) else x
def suggest(tables,question,rows):
    data=collections.defaultdict(list)
    for i,packed in rows or []:
        data[i].append(json.loads(packed))
    pairs=[]
    examples=[]
    literals=[]
    for i,(t,cols) in enumerate(tables.items()):
        rec=data[i]
        if not rec:continue
        ds={c:[] for c in cols}
        for c,values in zip(cols,zip(*rec),strict=True):
            ds[c]=list(values)
            uniq=list(dict.fromkeys(v for v in values if v is not None and v!=''))
            matching=[v for v in uniq if isinstance(v,str) and 1<len(v)<=55 and re.search(r'(?<!\w)'+re.escape(v)+r'(?!\w)',question,re.I)]
            if matching:
                literals.append((t,c,sorted(matching,key=lambda s:-len(s))[:3]))
        for a,b in itertools.combinations(cols,2):
            x,y=ds[a],ds[b]
            shared=set();miss=0
            for u,v in zip(x,y):
                if u==v and type(u)==type(v):
                    if u is not None:shared.add(u)
                else:miss+=1
            if len(shared)>=2 and miss<=1 and miss<=len(rec)*0.25:
                pairs.append((miss,-len(shared),t,a,b))
        field=[]
        for c in cols:
            values=list(dict.fromkeys(v for v in ds[c] if v is not None and v!=''))
            ex=[clean(v) for v in values[:2] if not isinstance(v,str) or len(v)<=36]
            field.append(c+(' e.g. '+json.dumps(ex,ensure_ascii=False,separators=(',',':')) if ex else ''))
        examples.append(t+' ('+', '.join(field)+')')
    pairs.sort()
    # Ignore clusters of multiple indistinguishable attributes with no unique partner.
    count=collections.Counter((t,c) for _,_,t,a,b in pairs for c in [a,b])
    pairs=[(t,a,b) for _,_,t,a,b in pairs if count[t,a]==count[t,b]==1]
    return dict(pairs=pairs,literals=literals,examples=examples)
def report(question,schema,probe):
    tables=logical(schema)
    sql=probe_sql(tables)
    rows=probe(sql)
    payload=suggest(tables,question,rows)
    return payload,dict(sql=sql,failed=rows is None,sample_rows=len(rows or []),
        digest=sha(json.dumps(rows,ensure_ascii=False,separators=(',',':'))))
