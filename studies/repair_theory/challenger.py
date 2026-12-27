"""One scope-limited SQL rewrite. Input is a question, its logical schema and an original SQL.
No access to other states, privately added columns, synthetic intervention types or answer labels.
"""
from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError

def conjuncts(node):
    if isinstance(node,exp.Paren):yield from conjuncts(node.this)
    elif isinstance(node,exp.And):
        yield from conjuncts(node.left)
        yield from conjuncts(node.right)
    else:yield node

def logical(schema):
    result={}
    for chunk in schema.split('|'):
        if ':' not in chunk:continue
        name,fields=chunk.casefold().split(':',1)
        name=name.strip()
        if name.isidentifier() and not name.startswith('sqlite_'):
            result[name]={s.strip() for s in fields.split(',') if s.strip().isidentifier()}
    return result

def compact(expr):
    return f"LOWER(REPLACE({expr}, ' ', ''))"

def generate(question,schema,sql):
    try:
        stmt=parse_one(sql,read='sqlite')
        if not isinstance(stmt,exp.Select) or not stmt.args.get('where'):return
        if any(stmt.args.get(s) for s in ('group','having','qualify','limit','offset','with_')):return
        if stmt.find(exp.AggFunc,exp.Window,exp.Command,exp.Into):return
        if not all(isinstance(x.unalias(),(exp.Column,exp.Star)) for x in stmt.expressions):return
        tables=logical(schema)
        sources=[stmt.args.get('from_'),*stmt.args.get('joins',[])]
        if any(not x or not isinstance(x.this,exp.Table) for x in sources):return
        scope={x.this.alias_or_name.casefold():x.this.name.casefold() for x in sources}
        if not set(scope.values())<=tables.keys():return
        for atom in conjuncts(stmt.args['where'].this):
            if not isinstance(atom,exp.EQ):continue
            c,v=atom.left,atom.right
            if isinstance(c,exp.Literal):c,v=v,c
            if not isinstance(c,exp.Column) or not isinstance(v,exp.Literal) or not v.is_string:continue
            if not v.this.strip() or v.this.casefold() not in question.casefold():continue
            key=c.name.casefold()
            owners=[t for a,t in scope.items() if (not c.table or a==c.table.casefold()) and key in tables[t]]
            if len(owners)!=1:continue
            cs=c.sql('sqlite');vs=v.sql('sqlite')
            guard=atom.sql('sqlite')+' OR '+compact(cs)+' = '+compact(vs)
            # Table/column names come from the logical schema only. A suffix is a heuristic, not a key proof.
            paths=[]
            for t,fields in sorted(tables.items()):
                if t in scope.values() or key not in fields:continue
                ids=[x for x in fields if x!=key and x.endswith('id')]
                if len(ids)==1:paths.append((t,ids[0]))
            # Reparse a fresh tree for each edit to avoid sharing mutated nodes.
            def build(expr):
                replacement=parse_one('('+expr+')',read='sqlite')
                clone=stmt.copy()
                index=next(j for j,x in enumerate(conjuncts(stmt.args['where'].this)) if x is atom)
                target=list(conjuncts(clone.args['where'].this))[index]
                target.replace(replacement)
                return clone.sql(dialect='sqlite',comments=False)
            norm=build(guard)
            if len(paths)!=1:return {'normalize':norm,'challenge':norm,'lookup':False}
            t,ident=paths[0]
            key_text='"'+key+'"'
            query=f'SELECT "{ident}" FROM "{t}" WHERE '+compact(key_text)+' = '+compact(vs)
            return {'normalize':norm,'challenge':build(guard+' OR '+cs+' IN ('+query+')'),'lookup':True}
    except (SqlglotError,ValueError,TypeError,AttributeError,RecursionError):return
