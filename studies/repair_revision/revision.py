"""Queries and action choices. No oracle, DB handle, changed column or task identifier."""
from pathlib import Path
import itertools,json,re,sys
from collections import defaultdict
from sqlglot import exp,parse_one
from sqlglot.errors import SqlglotError

S=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(S/x) for x in ('repair_algorithm','repair_main','quality_b200','repair_theory')]
import repair as old
import observations
from finalize import fork
from light import substantive
from challenger import conjuncts

def ast(sql):
    return old.parse(sql)

def emit(t):
    return old.render(t)

def matched_word(text,question):
    return bool(text.strip() and text.casefold() in question.casefold())

def colname(c):
    return c.name.casefold()

def separated(v):
    # Only reduce a separator explicitly present BETWEEN words in the question.
    # Do not strip the stored data, canonicalize identifiers or change case on these alternatives.
    if not re.fullmatch(r'[^\W\d_]+(?: [^\W\d_]+)+',v):return None
    return v.replace(' ','')

def owner(node,col,tables):
    scopes=old.local_tables(node)
    owners=[t for k,t in scopes.items() if (not col.table or col.table.casefold()==k)
            and colname(col) in tables.get(t,())]
    return owners[0] if len(owners)==1 else None

def eq_rule(node,atom,question,tables):
    c,v=atom.left,atom.right
    if isinstance(c,exp.Literal):c,v=v,c
    coll=c if isinstance(c,exp.Collate) else None
    if coll:c=coll.this
    if not isinstance(c,exp.Column) or not isinstance(v,exp.Literal):return None
    table=owner(node,c,tables)
    if not table:return None
    lhs=c.sql('sqlite')
    key=colname(c)
    val=v.this
    choices=[]
    tags=[]
    if not v.is_string and val in ('0','1') and (re.match(r'^(?:is|has|can|flag)(?:_|\w)',key)
            or not re.search(r'\b[01]\b',question)):
        truth="'t','true','yes','y'" if val=='1' else "'f','false','no','n'"
        choices.append(f"(typeof({lhs})='text' AND lower({lhs}) IN ({truth}))")
        tags.append('boolean')
    elif v.is_string and matched_word(val,question):
        shorter=separated(val)
        if shorter:
            lit=exp.Literal.string(shorter).sql('sqlite')
            choices.append(f"({lhs}={lit})")
            tags.append('internal')
        scope=old.local_tables(node)
        edges=[]
        for t,fields in sorted(tables.items()):
            if t in scope.values() or key not in fields:continue
            ids=[f for f in fields if f!=key and f.endswith('id')]
            if len(ids)==1:edges.append((t,ids[0]))
        if len(edges)==1 and re.search(r'[a-zA-Z]',val):
            # A key-label bridge is admitted only on integer-valued source rows and
            # a unique integer key among exact matches for the text in the other relation.
            t,idx=edges[0]
            text=v.sql('sqlite')
            sub=(f'SELECT MIN("{idx}") FROM "{t}" WHERE "{key}" COLLATE NOCASE = {text} '
                 f'AND typeof("{idx}") = \'integer\' HAVING COUNT(DISTINCT "{idx}")=1')
            choices.append(f"(typeof({lhs})='integer' AND {lhs} IN ({sub}))")
            tags.append('lookup')
    if not choices:return None
    return parse_one('('+' OR '.join([atom.sql('sqlite'),*choices])+')',read='sqlite'),tags

def predicates(sql,question,tables):
    root=ast(sql)
    if not root:return sql,[]
    tags=[]
    # Restrict to conjuncts of the outer WHERE. Leave negated or disjunctive predicates intact.
    where=root.args.get('where')
    if not where:return sql,[]
    for node in list(conjuncts(where.this)):
        if not isinstance(node,exp.EQ):continue
        change=eq_rule(root,node,question,tables)
        if change:
            alt,reasons=change
            node.replace(alt);tags.extend(reasons)
    return (emit(root),tags) if tags else (sql,[])

def shape(sql,question):
    t=ast(sql);q=question.casefold()
    if not t or t.args.get('distinct') or t.args.get('qualify'):return sql,[]
    out=t.expressions
    order=t.args.get('order')
    # Drop a helper used solely for an explicit ordering. Keep it when named in the output clause.
    if order and len(out)>=2 and all(isinstance(z.unalias(),exp.Column) for z in out):
        match=re.search(r'\b(?:in (?:the )?(?:ascending|descending|reverse|alphabetical|reversed)|sorted|ordered|order(?:ed)? by|sort(?:ed)? by|arranged)\b',q)
        if match:
            start=q[:match.start()]
            if ' and ' not in start and ',' not in start and ' along ' not in start:
                keys={colname(c) for c in order.find_all(exp.Column)}
                keep=[z for z in out if colname(z.unalias()) not in keys or
                      old.words(start)&old.words(z.unalias().name)]
                if len(keep)==1 and len(keep)<len(out):
                    t.set('expressions',keep)
                    return emit(t),['sort_only']
    # Preserve the ordinal positions in the user's enumerated fields, resolving one unlabelled slot by elimination.
    if len(out)==2 and all(isinstance(z.unalias(),exp.Column) for z in out):
        head=re.split(r'\b(?:of|who|for|from|that|where|with|by|which|whose)\b',q)[0]
        parts=[old.words(x) for x in re.split(r',(?:\s*and\s*)?|\band\b',head) if x.strip()]
        if len(parts)==2:
            keys=[old.words(z.unalias().name) for z in out]
            same=sum(len(a&b) for a,b in zip(keys,parts))
            rev=sum(len(a&b) for a,b in zip(keys,parts[::-1]))
            if rev>same and not (order and order.find(exp.Literal)):
                t.set('expressions',out[::-1]);return emit(t),['slots']
    # A group key used only in the definition of a per-group metric need not be returned.
    return sql,[]

def ambiguity_pair(qs):
    if len(qs)!=2:return False
    a,b=map(ast,qs)
    if not a or not b:return False
    return old.same_skeleton(a,b)

def possible_reuse(qs,r):
    return r!='deduplication' and not any(re.search(
        r'\b(limit|offset|over|random|recursive|pragma|rowid|current_time|current_date|current_timestamp|typeof|sum|avg|group_concat|strftime|julianday)\b',s,re.I) for s in qs)

def links(stmt,tables):
    for j in stmt.args.get('joins',[]):
        on=j.args.get('on')
        if not on:continue
        for node in conjuncts(on):
            if not isinstance(node,exp.EQ):continue
            a,b=node.left,node.right
            if not isinstance(a,exp.Column) or not isinstance(b,exp.Column):continue
            t,u=owner(stmt,a,tables),owner(stmt,b,tables)
            if t and u and t!=u:yield a,t,b,u

def risky_join(q,tables):
    for a,t,b,u in links(q,tables):
        i,j=colname(a),colname(b)
        if i==j and not i.endswith(('id','key','code')):return True
        if i!=j and not any(x.endswith(('id','key','code')) for x in (i,j)):return True
        if i.endswith('id')!=j.endswith('id') and (i.endswith('name') or j.endswith('name')):return True
    return False

def reconcile_join(q,tables,rows):
    # Inspect one paid sample, not the database catalog. Only a clear text/numeric
    # mismatch and a unique, overlapping key candidate can change a join.
    vals=defaultdict(list)
    for i,packed in rows or []:
        t=list(tables)[i]
        for name,value in zip(tables[t],json.loads(packed),strict=True):
            if value is not None:vals[t,name].append(value)
    rev=q.copy()
    changed=False
    for a,t,b,u in links(rev,tables):
        for x,s,y,d in ((a,t,b,u),(b,u,a,t)):
            left=vals[s,colname(x)];right=vals[d,colname(y)]
            if not left or not right or not all(isinstance(z,int) for z in left):continue
            if not all(isinstance(z,str) and re.search('[a-zA-Z]',z) for z in right):continue
            keys=[]
            for f in tables[d]:
                values=vals[d,f]
                if not f.endswith(('id','key','code')) or not values:continue
                if len(set(values))!=len(values) or not all(isinstance(z,int) for z in values):continue
                matches=len(set(values)&set(left))
                if matches<2:continue
                entity=old.stem(d).replace('_','')
                priority=int(f.replace('_','') in ('id',entity+'id','uid'))
                keys.append(((priority,matches),f))
            keys.sort(reverse=True)
            if keys and (len(keys)==1 or keys[0][0]>keys[1][0]):
                y.set('this',exp.to_identifier(keys[0][1],quoted=True))
                changed=True
                break
    return rev if changed else None

def wildcard(q):
    return q is not None and len(q.expressions)==1 and q.expressions[0].is_star

def field_probe(question,schema,queries,operation,probe):
    """Use one sample only when the candidate pair lacks a structural alternative."""
    if not queries:return queries,[]
    q=ast(queries[0]);tables=observations.logical(schema)
    if not q:return queries,[]
    scope=old.local_tables(q)
    if not scope or not set(scope.values())<=tables.keys():return queries,[]
    star=wildcard(q) and len(scope)==1 and not re.search(
        r'\b(?:all (?:the )?(?:information|attributes|columns|fields)|everything|full (?:information|records))\b',question,re.I)
    pairable=possible_reuse(queries,operation)
    alt=ast(queries[1]) if len(queries)>1 else q
    def names(t):return {colname(x) for x in t.find_all(exp.Column)}
    shared=names(q) & names(alt) if alt else set()
    # Protect a distinct structural explanation. A matched pair pays no speculative read.
    missing_variant=(pairable and shared and alt and len(q.expressions)==len(alt.expressions) and names(q)==names(alt)
                     and not ambiguity_pair(queries))
    suspect=risky_join(q,tables) and (pairable or len(set(queries))==1 or
              any(re.search(r'\btypeof\(',s,re.I) for s in queries))
    if not star and not missing_variant and not suspect:return queries,[]
    rows=probe(observations.probe_sql(tables))
    profile=observations.suggest(tables,question,rows)
    pairs=profile['pairs']
    if suspect:
        revised=reconcile_join(q,tables,rows)
        if revised:
            sql=emit(revised)
            twin=fork(sql,pairs) if pairable else None
            return ([sql,twin] if twin else [sql]),['join_key']
    if star:
        fields=[(t,x,y) for t,x,y in pairs if t in scope.values()]
        if len(fields)==1:
            t,x,y=fields[0]
            choices=[]
            for field in [x,y]:
                z=q.copy();z.set('expressions',[exp.column(field,quoted=True)])
                choices.append(emit(z))
            return (choices if pairable else choices[:1]),['star_role']
    if missing_variant:
        for t,x,y in pairs:
            if (x in shared)==(y in shared):continue
            revised=fork(queries[0],[(t,x,y)])
            if revised and revised not in queries:return [queries[0],revised],['role_pair']
    return queries,['no_pair']

def named_projection(sql,question,tables):
    """Resolve a SELECT * only when a single entity/attribute in the question names one field."""
    q=ast(sql)
    if not wildcard(q) or q.args.get('distinct') or q.args.get('group'):return sql,[]
    target=old.lone_table(q)
    if target not in tables:return sql,[]
    text=question.casefold()
    if re.search(r'\b(all (?:the )?(?:information|attributes|columns|fields)|everything|full (?:information|records))\b',text):return sql,[]
    head=re.split(r'\b(?:whose|where|with|for|that|who|when|sorted|ordered|in|from|by)\b',text)[0]
    name=old.words(target)
    if not name & old.words(head):return sql,[]
    roles=old.words(head)-name-{'the','list','find','all','what','are','which','show','me','and','give','every','return','a'}
    matches=[f for f in tables[target] if roles & old.words(f)]
    if not matches and re.search(r'\b(?:which|what)\b',head):
        matches=[f for f in tables[target] if 'name' in old.words(f)]
    if len(matches)!=1:return sql,[]
    q.set('expressions',[exp.column(matches[0],quoted=True)])
    return emit(q),['named_projection']

def propose(question,schema,raw,operation,sample,allow_rows=True,allow_shape=True):
    # Same base transformations and per-request charge as the frozen algorithm.
    used=False
    def once(q):
        nonlocal used
        assert not used
        used=True
        return sample(q)
    base=old.repair(question,schema,raw,once,repair_type=operation)
    tables=old.columns(schema)
    tags=['base_probe'] if used else []
    proposed=[]
    try:
        for s in base:
            if allow_shape:
                s,actions=shape(s,question);tags+=actions
            if allow_rows:
                s,actions=predicates(s,question,tables);tags+=actions
            proposed.append(s)
        if allow_shape and not used:
            proposed,actions=field_probe(question,schema,proposed,operation,once)
            tags+=actions
        if used and len(proposed)>1 and not possible_reuse(proposed,operation) and (
                'base_probe' not in tags or ambiguity_pair(proposed)):
            proposed=proposed[:1]
            tags+=['reserve']
        return proposed,tags
    except (ValueError,TypeError,AttributeError,RecursionError,SqlglotError):
        return base,tags+['fallback']

def after(question,schema,raw,observations_paid):
    """Choose follow-up plans without reading the hidden data state or any reference."""
    if len(raw)<2 or raw[0]==raw[1] or len(observations_paid)!=2 or not all(x[0] for x in observations_paid):
        return {}
    if observations_paid[0][1]!=observations_paid[1][1]:return {}
    empty=observations_paid[0][2]
    base=old.repair(question,schema,raw,None)
    plans={}
    try:
        if empty:
            stmt=ast(raw[0])
            if stmt and not stmt.find(exp.AggFunc,exp.Window) and not any(
                stmt.args.get(s) for s in ('group','qualify','limit','offset','having','with_')):
                alt,tags=predicates(raw[0],question,old.columns(schema))
                if tags:plans['literal']=(alt,tags)
        if base:
            proposed,tags=shape(base[0],question)
            if not tags:proposed,tags=named_projection(proposed,question,old.columns(schema))
            if substantive(raw[0],proposed,empty):plans['structural']=(proposed,tags or ['static'])
        if 'structural' in plans:
            preferred,original_tags=plans['structural']
            if 'literal' in plans:
                preferred,add=predicates(preferred,question,old.columns(schema))
                original_tags=original_tags+add
            plans['combined']=(preferred,original_tags)
        elif 'literal' in plans:plans['combined']=plans['literal']
        elif not empty and base and ast(base[0]) and ast(base[0]).find(exp.Count):
            proposal,actions=predicates(base[0],question,old.columns(schema))
            if 'boolean' in actions:plans['combined']=(proposal,actions)
    except (ValueError,TypeError,AttributeError,RecursionError,SqlglotError):return {}
    return plans
