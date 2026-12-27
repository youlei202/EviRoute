"""Post hoc safeguard designed from development regressions. It cannot see scores."""
import re
from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError


def tree(sql):
    try:
        stmt = parse_one(sql,read='sqlite')
        return stmt if isinstance(stmt,exp.Select) else None
    except (SqlglotError, RecursionError,ValueError,TypeError):
        return None


def protect(question, prefix, tags, seq, proposal=None):
    """Preserve supported bindings, direct frequency rankings and scalar output contracts."""
    if not prefix or prefix[-1]['failure'] or not prefix[-1]['rows'] or prefix[-1]['cols'] != 1:
        return None
    query=prefix[-1]['sql']
    n=seq.index(query)
    if any(t in (f'{n}_dictionary',f'{n}_mention',f'{n}_code_map',f'{n}_null_label') for t in tags):
        return 'binding'
    old=tree(query)
    if old is None:
        return None
    group,order,limit=(old.args.get(k) for k in ('group','order','limit'))
    if group and order and limit and len(group.expressions)==1 and len(old.expressions)==1:
        output=old.expressions[0].unalias()
        key=group.expressions[0]
        if (isinstance(output,exp.Column) and isinstance(key,exp.Column)
                and output.name.casefold()==key.name.casefold()
                and isinstance(order.expressions[0].this,exp.Count)):
            return 'frequency'
    if proposal:
        new=tree(proposal)
        prompt=question.split('\nContext:',1)[0]
        plural=re.search(r'[,;&/]|\b(?:and|along|both|also|each|per|include|including|list all|all columns|details|fields|respectively)\b',prompt,re.I)
        if new is not None and len(new.expressions)>1 and not plural:
            return 'width'
    return None
