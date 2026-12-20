"""Cross-check the small example with a Bellman recursion, independent of verify_witness.py."""
from fractions import Fraction as R
from itertools import product

def evaluate(p,r,server):
    # d and j independent uniforms, followed by noisy route and audit availability.
    omega = {(d,j,s,t): R(1,4)*(p if j==s else 1-p)*(r if t else 1-r)
             for d,j,s,t in product(range(2),repeat=4)}
    omega = {w:u for w,u in omega.items() if u}
    cost = {'q':1,'a':1,'b':1,'audit':2}
    if server:
        cost['server']=2
    def reply(w,x):
        d,j,s,t = w
        if x=='q': return s
        if x=='audit': return (t, d if t else None)
        if x=='server': return (s,d,s==j)
        return (d, x=='ab'[j])
    def complete(w,h):
        d,j,s,t=w
        if 'audit' in h and t: return True
        if 'server' in h and s==j: return True
        return 'q' in h and 'ab'[j] in h
    def value(ww, h, budget, observe):
        best = sum((omega[w] for w in ww if complete(w,h)), R(0))
        for x,c in cost.items():
            if c>budget: continue
            bins={}
            for w in ww:
                bins.setdefault(reply(w,x) if observe else None,[]).append(w)
            best=max(best,sum(value(k,h+(x,),budget-c,observe) for k in bins.values()))
        return best
    v0=value(omega,(),2,False)
    v1=value(omega,(),2,True)
    tq=value(omega,('q',),1,False)
    sq=sum(value([w for w in omega if w[2]==s],('q',),1,True) for s in (0,1))
    assert (tq,sq,v0,v1)==(R(1,2),p,max(R(1,2),r,p if server else 0),max(r,p))

cases=list(product([R(i,16) for i in range(8,17)],[R(j,16) for j in range(17)],(True,False)))
for x in cases: evaluate(*x)
print('Passed',len(cases),'exact checks of forced-blind, forced-seen, V0 and V1')
