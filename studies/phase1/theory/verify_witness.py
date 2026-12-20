"""Finite witness check only. No project data or model calls. Python 3."""
from fractions import Fraction as R
from itertools import product

def check(p, r, compiled):
    # d: record, j: source with matching version, s: signal, t: direct audit succeeds.
    worlds = {}
    for d, j, s, t in product(range(2),repeat=4):
        u = R(1,4) * (p if s==j else 1-p) * (r if t else 1-r)
        if u:
            worlds[(d,j,s,t)] = u
    assert sum(worlds.values())==1
    assert all(sum(u for (d,j,s,t),u in worlds.items() if s==s0 and d==d0)==R(1,4)
               for s0, d0 in product(range(2), repeat=2))
    names = ('q','a','b')
    cost = {'q':1,'a':1,'b':1,'direct':2}
    if compiled:
        cost['server']=2
    plans=[()]+[(x,) for x in cost]+list(product(names, repeat=2))

    def got(w, plan):
        d,j,s,t=w
        if plan==('direct',): return t
        if plan==('server',): return s==j
        return ('q' in plan and ('a','b')[j] in plan)
    def score(f):
        return sum(u for w,u in worlds.items() if got(w,f(w)))
    def obs(w,x):
        d,j,s,t=w
        return s if x=='q' else (d, x==('a','b')[j])
    fixed = max(score(lambda w:plan) for plan in plans)
    blind = max(score(lambda w:plan) for plan in plans if plan[:1]==('q',))
    contingent = {}
    for x in names:
        alphabet = sorted({obs(w,x) for w in worlds})
        best=R(0)
        for replies in product(((),('q',),('a',),('b',)),repeat=len(alphabet)):
            policy = dict(zip(alphabet,replies))
            best=max(best,score(lambda w:(x,)+policy[obs(w,x)]))
        contingent[x]=best
    seen=contingent['q']
    adaptive=max(fixed,*contingent.values())
    assert seen==p and blind==R(1,2)
    assert fixed==max(r,p if compiled else R(1,2))
    assert adaptive==max(r,p)
    print(p,r,'yes' if compiled else 'no',blind,seen,seen-blind,fixed,seen-fixed,adaptive,adaptive-fixed)

print("p r server blind seen D* V0 forced_minus_V0 V1 V1_minus_V0")
for p,r,c in [(R(1,2),0,False),(1,0,False),(R(5,8),R(3,4),False),(R(7,8),R(3,4),False),(R(7,8),R(3,4),True)]:
    check(p,r,c)
