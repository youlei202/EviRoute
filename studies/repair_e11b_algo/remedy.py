"""Evidence-conditioned predicate repair. Only a fixed, bounded read can supply values."""
from collections import Counter, defaultdict
from pathlib import Path
import math
import re
import sys
import unicodedata

from sqlglot import exp
from sqlglot.errors import SqlglotError

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'repair_revision'))
import revision

# Bounds on work and data admitted to the rewriter. No DB metadata or answer cache.
WIDTH=10
DEPTH=512
RELATIONS=4
MAX_TEXT=144
CLIPPED='\x00'
FAILURES=(ValueError,TypeError,AttributeError,RecursionError,SqlglotError,IndexError,KeyError,OverflowError)

def catalog(schema):
    result={}
    for group in schema.split('|'):
        name,sep,cols=group.partition(':')
        name=name.strip()
        if not sep or not name or '\x00' in group or name.casefold().startswith('sqlite_'):continue
        fields={c.strip().casefold():c.strip() for c in cols.split(',') if c.strip()}
        result[name.casefold()]=(name,fields)
    return result

def field(stmt,col,schema):
    if not isinstance(col,exp.Column):return None
    scope=revision.old.local_tables(stmt)
    k=col.name.casefold()
    found=[(t,k) for a,t in scope.items() if (not col.table or col.table.casefold()==a)
           and t in schema and k in schema[t][1]]
    return found[0] if len(found)==1 else None

def tokens(text):
    text=unicodedata.normalize('NFKD',str(text).casefold())
    return re.findall(r'[^\W_]+',''.join(c for c in text if not unicodedata.combining(c)))
def surface(text):
    return ' '.join(tokens(text))
def compact(text):
    return ''.join(tokens(text))
def mention(value,text):
    key=surface(value)
    return key and ' '+key+' ' in ' '+text+' '

def unwrap(node):
    while isinstance(node,(exp.Paren,exp.Collate)):node=node.this
    return node

def claim(atom):
    """Allow an atomic predicate, its existing normalized alternative, or a null/blank pair."""
    atom=unwrap(atom)
    if isinstance(atom,exp.Or):
        left,right=claim(atom.left),claim(atom.right)
        if not left or not right or left[0]!=right[0]:return None
        a,b=left[1],right[1]
        if a in (None,'') and b in (None,''):return left[0],None
        if (a is None or b is None) and any(
                re.search(r'\b(?:missing|unspecified|unknown|null|not (?:available|specified))\b',str(x),re.I)
                for x in (a,b)):
            return left[0],None
        if a and b and compact(a)==compact(b):return left
        return None
    if isinstance(atom,exp.Is) and isinstance(atom.expression,exp.Null):
        return unwrap(atom.this),None
    if isinstance(atom,exp.EQ):
        c,v=unwrap(atom.left),unwrap(atom.right)
        if isinstance(c,exp.Literal):c,v=v,c
        if isinstance(v,exp.Literal) and len(v.this)<=MAX_TEXT:
            return c,v.this
    return None

def slots(stmt,schema):
    where=stmt.args.get('where')
    if not where:return
    for atom in revision.conjuncts(where.this):
        val=claim(atom)
        if not val:continue
        c,s=val
        fk=field(stmt,c,schema)
        if not fk:continue
        if s and not any(ch.isalpha() for ch in s) and not re.search(r'(?:code|key|id)$',fk[1]):continue
        yield atom,c,fk,s

def order_field(stmt,schema):
    order=stmt.args.get('order')
    if not order or not stmt.args.get('limit') or stmt.args.get('group'):return None
    key=order.expressions[0]
    if key.args.get('desc') or not key.args.get('nulls_first'):return None
    fk=field(stmt,key.this,schema)
    return (key.this,fk) if fk else None

def related(key):
    return re.sub(r'(?:[_\s]*(?:code|key|id|label|name|descr(?:iption)?))$','',key)

def plan(trees,schema):
    """Start with predicate columns. Admit code-label neighbors, ordered by evidence need."""
    fields=defaultdict(list)
    def add(t,k):
        if k not in fields[t]:fields[t].append(k)
    for tree in trees:
        if tree is None:continue
        for atom,c,(t,k),s in slots(tree,schema):add(t,k)
        order=order_field(tree,schema)
        if order:add(*order[1])
    seeds=[(t,k) for t,keys in fields.items() for k in keys]
    for t,k in seeds:
        root=related(k)
        if len(root)<2:continue
        for u,(_,cols) in schema.items():
            peers=[f for f in sorted(cols) if f!=k and related(f)==root]
            if k in cols and peers:
                add(u,k)
                for f in peers:add(u,f)
    return [(t,fields[t][:WIDTH]) for t in list(fields)[:RELATIONS]]

def quote(name):return '"'+name.replace('"','""')+'"'

def probe_sql(planned,schema):
    # No answer SQL, user literal or schema expression is interpolated.
    parts=[]
    size=max(len(cols) for t,cols in planned)
    for i,(t,keys) in enumerate(planned):
        name,fields=schema[t]
        cols=[]
        for k in keys:
            f=quote(fields[k])
            # Never mistake a clipped string or blob for a witness of a SQL NULL.
            cols.append(f"CASE WHEN typeof({f})='blob' OR length({f})>{MAX_TEXT} THEN char(0) ELSE {f} END")
        terms=','.join(cols+['NULL']*(size-len(cols)))
        parts.append(f'SELECT {i}, * FROM (SELECT {terms} FROM {quote(name)} LIMIT {DEPTH})')
    return ' UNION ALL '.join(parts)

def profiles(planned,rows):
    data=defaultdict(list)
    for idx,*values in rows:
        t,keys=planned[idx]
        for k,val in zip(keys,values):data[t,k].append(val)
    return data

def morph(a,b):
    if a==b:return True
    if min(len(a),len(b))<4:return False
    def stem(s):
        return re.sub(r'(?:ional|ion|ing|ed|s)$','',s)
    aa,bb=stem(a),stem(b)
    if len(aa)>=4 and aa==bb:return True
    # Short spelling differences in a longer term, never in IDs.
    return len(aa)==len(bb) and len(aa)>=6 and sum(x!=y for x,y in zip(aa,bb))==1

def affinity(src,value):
    a,b=tokens(src),tokens(value)
    if not a or not b:return 0
    if ''.join(a)==''.join(b):return 10
    if any(w.isdigit() for w in a+b):return 0
    if len(a)>=2 and ''.join(w[0] for w in a)==''.join(b):return 9
    if len(b)>=2 and ''.join(w[0] for w in b)==''.join(a):return 9
    if len(a)==len(b) and all(morph(x,y) for x,y in zip(a,b)):return 8
    if len(''.join(a))>=5 and all(any(morph(x,y) for y in b) for x in a):return 7
    if len(a)>1 and len(b)==1 and len(b[0])>=5 and b[0] in a:return 6
    return 0

def literal(value):
    if isinstance(value,str):return exp.Literal.string(value)
    return exp.Literal.number(str(value))

def choose_value(key,s,text,data):
    samples=data[key]
    observed=Counter(v for v in samples if isinstance(v,str) and v and '\x00' not in v)
    complete=len(samples)<DEPTH and CLIPPED not in samples
    # A missing sample value never suffices for a repair. In a truncated sample,
    # demand both a low-cardinality domain and a repeated positive witness.
    small=0<len(observed)<=64 and (complete or len(observed)*4<=sum(observed.values()))
    def corroborated(v):return complete or observed[v]>=2
    if not s:
        if not small:return None
        hits=[v for v in observed if len(tokens(v))>=2 and len(compact(v))>=7 and mention(v,text)]
        if len(hits)==1 and corroborated(hits[0]):return hits[0],'null_label'
        return None
    if not compact(s) or any(v.casefold()==s.casefold() for v in observed):return None
    if s.isdigit() and mention(s,text):return None
    if small and not s.isdigit():
        scored=defaultdict(list)
        for v in observed:
            rank=affinity(s,v)
            if rank:scored[rank].append(v)
        if scored:
            top=max(scored)
            if len(scored[top])==1 and corroborated(scored[top][0]):
                return scored[top][0],'dictionary'
        # Accept the explicit value in the question if a coarser guess has no support.
        hits=[v for v in observed if len(compact(v))>=5 and mention(v,text)
              and (set(tokens(v))&set(tokens(s)) or not mention(s,text))]
        if len(hits)==1 and corroborated(hits[0]):return hits[0],'mention'
    # Lexical witness in free-form text. Only expand a quoted term attested
    # inside multiple distinct values, never a partial match to an identifier.
    if len(observed)>64 and len(compact(s))>=5 and mention(s,text) and not re.search(r'[%_]',s):
        if sum(bool(mention(s,surface(v))) for v in observed)>=3:return s,'substring'
    # A sampled code-label correspondence must be one-to-one on the
    # observed relation. The same code column must exist at the destination.
    t,k=key
    root=related(k)
    if len(root)<2 or not (observed or any(v is not None for v in samples)):return None
    matches=set()
    for (u,f),labels in list(data.items()):
        if f==k or related(f)!=root or (u,k) not in data:continue
        pairs=[(code,v) for code,v in zip(data[u,k],labels)
               if code is not None and code!=CLIPPED and isinstance(v,str) and len(compact(v))>=3 and '\x00' not in v]
        if len(set(pairs))<3:continue
        if len({c for c,v in pairs})!=len(set(pairs)) or len({v for c,v in pairs})!=len(set(pairs)):continue
        for code,v in pairs:
            if not mention(v,text) or str(code)==s:continue
            if isinstance(code,float) and not math.isfinite(code):continue
            if len(labels)>=DEPTH and pairs.count((code,v))<2:continue
            if len(compact(s))>3 and compact(v)!=compact(s):continue
            if (isinstance(code,str) and '\x00' in code) or not isinstance(code,(str,int,float)):continue
            if not any(type(x) is type(code) for x in samples):continue
            matches.add(code)
    if len(matches)==1:return next(iter(matches)),'code_map'
    return None

def rewrite(tree,sql,text,schema,data):
    if tree is None:return sql,[]
    tags=[]
    for atom,c,key,s in list(slots(tree,schema)):
        if key not in data:continue
        candidate=choose_value(key,s,text,data)
        if candidate is None:continue
        v,reason=candidate
        if reason=='substring':
            alt=exp.Like(this=c.copy(),expression=literal('%'+s+'%'))
        else:
            alt=exp.EQ(this=c.copy(),expression=literal(v))
        atom.replace(alt)
        tags.append(reason)
    order=order_field(tree,schema)
    if order:
        column,key=order
        vals=data.get(key,())
        if None in vals and any(x is not None and x!=CLIPPED for x in vals) and not re.search(r'\b(null|missing|unknown|empty)\b',text):
            where=tree.args.get('where')
            if not where or not any(c.name.casefold()==key[1] for c in where.find_all(exp.Column)):
                pred=exp.Not(this=exp.Is(this=column.copy(),expression=exp.Null()))
                tree=tree.where(pred)
                tags.append('nullable_order')
    return (revision.emit(tree),tags) if tags else (sql,[])

def propose(question,schema,raw,operation,sample):
    """Single read, then return at most two hypotheses. Masking never changes the read plan."""
    safe=list(raw[:2])
    if not safe:return [],[]
    tags=[]
    try:
        # Keep the frozen static transformations. Its uncharged simulation receives no values.
        safe,_=revision.propose(question,schema,raw,operation,lambda sql:None)
        catalogued=catalog(schema)
        trees=[revision.ast(q) for q in safe]
        selected=plan(trees,catalogued)
        if not selected:
            if operation is None:return safe,['static']
            return revision.propose(question,schema,raw,operation,sample)
        query=probe_sql(selected,catalogued)
        if len(query)>65536:return safe,['probe_size']
        tags.append('domain_probe')
        rows=sample(query)
        if not rows:return safe,tags+['no_witness']
        data=profiles(selected,rows)
        output=[]
        text=surface(question)
        for i,(tree,sql) in enumerate(zip(trees,safe)):
            corrected,edits=rewrite(tree,sql,text,catalogued,data)
            output.append(corrected)
            tags.extend(str(i)+'_'+e for e in edits)
        return output,tags
    except FAILURES:
        return safe,tags+['fallback']
