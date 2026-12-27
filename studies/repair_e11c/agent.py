"""Single-request implementation. Supply a reviewer that returns just KEEP or final SQL."""
from shared import load_bench
from investigate import request, report
from prompt import render, extract, SYSTEM
from preserve import protect
from routing import alerts
from functools import lru_cache


@lru_cache(maxsize=1)
def runtime():
    import os
    return load_bench(os.environ.get('E11B_PANEL', 'bird'))


def repair(cx, question, schema, drafts, review, *, conservative=False, selective=False):
    """The SQLite connection must point to a dedicated read-only snapshot.

    schema is the visible 'table : column , ... | ...' string. drafts holds the
    original SQL strings, in generation order. review(system, user) returns the
    model's final answer (a string). No references or example IDs enter here.
    """
    b = runtime()
    import remedy
    item = dict(question=question, schema=schema)
    allowed = b.visible(schema)
    probe0 = {}
    prefix = []
    cached = {}

    def first_probe(query):
        return b.probe.probe(cx, schema, query, probe0)

    def issue(sql):
        if sql not in cached:
            cached[sql] = b.actually_run(cx,sql,allowed)
        return cached[sql]

    queries, tags = remedy.propose(question,schema,list(drafts),None,first_probe)
    best = None
    for sql in dict.fromkeys(queries):
        obs, res = issue(sql)
        prefix.append(dict(sql=sql, **{k:obs[k] for k in ('rows','cols','failure','ticks')}))
        if res is not None:
            best = sql
            break
    prior = len(cached) + int(bool(probe0))
    assert prior <= 3
    initial = cached[best][0]['label'] if best else None
    if conservative and (reason := protect(question,prefix,tags,queries)):
        return dict(sql=best, result=cached[best][1], label=initial, initial=initial, prior=prior,
                    review_action=reason, statements=prior, additional_digest=None)
    init = dict(prefix=prefix, raw=drafts)
    diagnostics = ''
    probe1 = {}
    source = 'masked'
    signals = []
    if prior <= 2:
        q, plan = request(item,init)
        rows = b.probe.probe(cx,schema,q,probe1)
        if rows is not None:
            signals = alerts(plan,rows,question)
            source = 'joint' if signals or not selective else 'profile'
            diagnostics = report(plan,rows,question)[source]
    answer = review(SYSTEM,render(item,init,diagnostics))
    candidate, action = extract(answer)
    if conservative and (reason := protect(question,prefix,tags,queries,candidate)):
        action, candidate = reason, None
    if candidate is not None:
        obs, res = issue(candidate)
        if res is not None:
            best = candidate
    count = len(cached) + int(bool(probe0)) + int(bool(probe1))
    assert count <= 4
    info, table = cached[best] if best else ({'label':None},None)
    return dict(sql=best, result=table, label=info['label'], initial=initial, prior=prior,
                review_action=action, statements=count, additional_digest=probe1.get('digest'),
                source=source, signals=signals)
