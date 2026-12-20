"""Conservative, offline recognition of bag counts in observed SQL.

No expected numerical values or model/arm labels are inputs. A successful match
records the result cell, its actual value, the source version, and the measure.
Unrecognized SQL must be reviewed separately. Only this study's join fragment.
"""
from dataclasses import dataclass
from itertools import product
import sqlglot
from sqlglot import exp
from t893b_inputs import variants
from t893c_score import _integer

@dataclass
class Rel:
    bag: tuple
    fields: dict

ONE=('unit',)
N=('N',-1)


def plain(e):
    while isinstance(e,(exp.Paren,exp.Alias)):
        e=e.this
    return e


def need(ok):
    if not ok:
        raise ValueError('outside certified fragment')


def label(e):
    return e.alias_or_name.lower()


def parse(s):
    return sqlglot.parse_one(s,read='duckdb')


class Reader:
    def __init__(self, request, tables):
        self.physical={t.lower():[Rel(('table',t.lower()),{
            field.lower():('column',t.lower(),field.lower()) for field,_ in cols})]
            for t,cols in tables.items()}
        self.roster=request['roster'].lower()
        self.keys={('column',self.roster,k.lower()) for k in request['keys']}
        self.versions={}
        for i,text in enumerate(variants(request['text'])):
            rel,=self.query(parse(text),self.physical)
            need(rel.bag[0]=='join' and rel.bag not in self.versions)
            self.versions[rel.bag]=i
        self.full={i for bag,i in self.versions.items() if all(b[0]=='left' for b in bag[2])}
        self.unique={i for bag,i in self.versions.items() if all(
            b[1][0]=='group' and b[1][2]==(b[3],) for b in bag[2])}

    def source(self,e,env):
        need(not e.alias_column_names)
        if isinstance(e,exp.Table):
            return env[e.name.lower()]
        if isinstance(e,exp.Subquery):
            return self.query(e.this,env)
        raise ValueError('source')

    def field(self,e,ctx):
        need(isinstance(e,exp.Column))
        name=e.name.lower()
        if e.table:
            return ctx[e.table.lower()].fields[name]
        found=[r.fields[name] for r in ctx.values() if name in r.fields]
        need(len(found)==1)
        return found[0]

    def where(self,e,ctx):
        e=plain(e)
        if isinstance(e,exp.Column):
            return self.field(e,ctx)
        need(isinstance(e,exp.EQ))
        a,b=e.this,e.expression
        if isinstance(b,exp.Column):
            a,b=b,a
        field=self.field(a,ctx)
        if isinstance(b,exp.Boolean) and b.this:
            return field
        need(isinstance(b,exp.Literal))
        return ('eq',field,b.sql())

    def bag(self,q,ctx):
        rels=list(ctx.values())
        if not rels:
            return ONE
        if all(r.bag==ONE for r in rels):
            need(not q.args.get('where') and all(not j.args.get('on') and not j.args.get('using')
                and not j.side for j in q.args.get('joins',[])))
            return ONE
        root=rels[0].bag
        need(root!=ONE)
        if q.args.get('where'):
            need(len(rels)==1 and root[0]=='table')
            return ('filter',root,self.where(q.args['where'].this,ctx))
        if len(rels)==1:
            return root
        need(root==('table',self.roster))
        parts=[]
        for j,rel in zip(q.args['joins'],rels[1:],strict=True):
            need(j.side in ('','LEFT') and j.kind in ('','INNER','OUTER') and not j.args.get('method'))
            need(rel.bag[0] in ('table','filter','group'))
            if j.args.get('using'):
                k,=j.args['using']
                lhs=rels[0].fields[k.name.lower()]
                rhs=rel.fields[k.name.lower()]
            else:
                on=plain(j.args['on'])
                need(isinstance(on,exp.EQ))
                lhs,rhs=self.field(on.this,ctx),self.field(on.expression,ctx)
                right=on.expression
                if rhs[:2]==('column',self.roster):
                    lhs,rhs=rhs,lhs
                    right=on.this
                need(not right.table or right.table.lower()==j.this.alias_or_name.lower())
            need(lhs[:2]==('column',self.roster) and rhs[0]=='column' and rhs in rel.fields.values())
            need(rhs[1]!=self.roster)
            parts.append(('left' if j.side else 'inner',rel.bag,lhs,rhs))
        return ('join',root,tuple(sorted(parts)))

    def count(self,e,ctx,bag):
        need(not e.expressions)
        arg=e.this
        distinct=isinstance(arg,exp.Distinct)
        if distinct:
            cols=arg.expressions
            if len(cols)==1 and isinstance(cols[0],exp.Tuple):
                cols=cols[0].expressions
            need({self.field(c,ctx) for c in cols}==self.keys)
        elif isinstance(arg,exp.Column):
            need(self.field(arg,ctx) in self.keys)
        else:
            need(isinstance(arg,exp.Star) or (isinstance(arg,exp.Literal) and arg.this=='1'))
        if bag==('table',self.roster):
            return N
        if bag[0]=='keys':
            return ('U',self.versions[bag[1]])
        return ('U' if distinct else 'T',self.versions[bag])

    def value(self,e,ctx,bag,env):
        e=plain(e)
        if isinstance(e,exp.Column):
            return self.field(e,ctx)
        if isinstance(e,exp.Literal):
            return ('label',str(e.this))
        if isinstance(e,exp.Count):
            return self.count(e,ctx,bag)
        if isinstance(e,exp.Subquery):
            rel,=self.query(e.this,env)
            need(rel.bag==ONE and len(rel.fields)==1)
            return next(iter(rel.fields.values()))
        if isinstance(e,exp.Sub):
            x=self.value(e.this,ctx,bag,env)
            y=self.value(e.expression,ctx,bag,env)
            need(y[0]=='U')
            if x==N:
                return ('M',y[1])
            if x==('T',y[1]):
                return ('E',y[1])
        raise ValueError('unknown expression')

    def project(self,q,ctx,env):
        bag=self.bag(q,ctx)
        outs=[]
        for index,e in enumerate(q.expressions):
            if isinstance(e,exp.Star) or (isinstance(e,exp.Column) and e.is_star):
                need(not any(e.args.get(k) for k in ('except_','replace','rename')))
                targets=[ctx[e.table.lower()]] if isinstance(e,exp.Column) else ctx.values()
                for r in targets:
                    outs.extend(r.fields.items())
            else:
                try:
                    v=self.value(e,ctx,bag,env)
                except (KeyError,ValueError,TypeError):
                    v=('opaque',index)
                outs.append((label(e) or '#'+str(index),v))
        need(len(dict(outs))==len(outs))
        group=q.args.get('group')
        if group or q.args.get('distinct'):
            need(not (group and q.args.get('distinct')))
            if group:
                need(not any(group.args.get(k) for k in ('rollup','cube','grouping_sets','all')))
                fields=[]
                for col in group.expressions:
                    if isinstance(col,exp.Literal) and col.is_int:
                        fields.append(outs[int(col.this)-1][1])
                    else:
                        fields.append(self.field(col,ctx))
            else:
                need(not q.args['distinct'].args.get('on'))
                fields=[v for _,v in outs]
            need(fields)
            if all(f[0]=='label' for f in fields):
                need(group and any(v[0] in ('T','U','N','E','M') for _,v in outs))
                bag=ONE
            elif bag[0]=='table' and bag[1]!=self.roster:
                need(all(f[0]=='column' for f in fields))
                bag=('group',bag,tuple(sorted(fields)))
                outs=[(k,v if v in fields else ('opaque',i)) for i,(k,v) in enumerate(outs)]
            else:
                need(set(fields)==self.keys and bag in self.versions)
                bag=('keys',bag)
                outs=[(k,v if v in fields else ('opaque',i)) for i,(k,v) in enumerate(outs)]
        elif bag!=ONE and any(isinstance(node,exp.Count) and node.find_ancestor(exp.Select) is q
                               and not node.find_ancestor(exp.Window) for node in q.find_all(exp.Count)):
            bag=ONE
        return Rel(bag,dict(outs))

    def query(self,q,env):
        need(not any(q.args.get(k) for k in ('qualify','limit','offset','sample','having')))
        env=env.copy()
        for c in q.ctes:
            need(not c.alias_column_names)
            try:
                env[c.alias.lower()]=self.query(c.this,env)
            except (KeyError,ValueError,TypeError,IndexError,AttributeError):
                env[c.alias.lower()]=[]
        if isinstance(q,exp.Union):
            need(not q.args.get('distinct') and not q.args.get('by_name'))
            both=self.query(q.this,env)+self.query(q.expression,env)
            names=both[0].fields.keys()
            return [Rel(r.bag,dict(zip(names,r.fields.values(),strict=True))) for r in both]
        need(isinstance(q,exp.Select))
        sources=([q.args['from_'].this] if q.args.get('from_') else [])+[j.this for j in q.args.get('joins',[])]
        names=[s.alias_or_name.lower() for s in sources]
        need(len(set(names))==len(names))
        opts=[self.source(s,env) for s in sources]
        need(all(opts))
        if any(len(x)>1 for x in opts):
            need(len(opts)==1 and q.args.get('group') and len(q.args['group'].expressions)==1)
            by=q.args['group'].expressions[0]
            need(isinstance(by,exp.Column))
            labels=[r.fields[by.name.lower()] for r in opts[0]]
            need(all(v[0]=='label' for v in labels) and len(set(labels))==len(labels))
        return [self.project(q,dict(zip(names,x)),env) for x in product(*opts)]

    def evidence(self,step):
        reply=step['reply']
        if not reply['ok'] or reply['truncated'] or not reply['rows']:
            return []
        try:
            result=self.query(parse(step['action']['sql']),self.physical)
            need(all(r.bag==ONE for r in result) and len(reply['rows'])<=len(result))
            out=[]
            for row_no,row in enumerate(reply['rows']):
                matches=[]
                for rel in result:
                    fields=list(rel.fields.values())
                    need(len(fields)==len(row))
                    if all(f[0]!='label' or f[1]==str(val) for f,val in zip(fields,row)):
                        matches.append(fields)
                need(len(matches)==1)
                for col,(sym,val) in enumerate(zip(matches[0],row)):
                    if sym[0] in ('N','M','E','U','T'):
                        out.append((step['id'],row_no,col,*sym,_integer(val)))
            return out
        except (KeyError,ValueError,TypeError,IndexError,AttributeError,ArithmeticError,sqlglot.errors.SqlglotError):
            return []
