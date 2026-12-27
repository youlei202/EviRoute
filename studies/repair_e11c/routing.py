"""Reveal targeted evidence when it shows a competing representation or join mismatch."""
import json
import re


def alerts(plan_data, rows, question):
    _, tests, _ = plan_data
    by = {}
    for kind, i, cell in rows:
        if kind in ('v','j'):
            by.setdefault((kind,i),[]).append(json.loads(cell))
    signals=set()
    for i,(_,asked) in enumerate(tests):
        values=[str(v[0]) for v in by.get(('v',i),[])]
        if values and not any(s.casefold()==asked.casefold() for s in values):
            signals.add('variant')
    inclusive = re.search(r'\b(all|each|every|including|without|zero|even|missing|no)\b',question,re.I)
    countable = re.search(r'\b(count|average|mean|sum|different|distinct|unique|total|percentage|ratio|per)\b',question,re.I)
    for (kind,i), data in by.items():
        if kind!='j':
            continue
        n,match,total=data[0]
        if n>0 and (match==0 or (match<n and inclusive)):
            signals.add('loss')
        if total>match and countable:
            signals.add('fanout')
    return sorted(signals)
