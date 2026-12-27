"""Reissue SQL on the original public database images, separate from the experiment runner."""
import argparse, csv, gzip, json, os, re, sqlite3, time, zipfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from itertools import product
from pathlib import Path
from fixtures import HERE, REPAIRS, canonical, reconstruct, sha, snapshot, source
from controls import collect, columns, column_eval, table

def execute(db,sql,tally,readable=None):
    if not isinstance(sql,str) or len(sql)>65536 or not re.match(r'^\s*(?:SELECT|WITH)\b',sql,re.I):
        tally['rejected']+=1
        return None,None
    reads=set()
    fn=set()
    def auth(a,x,y,base,cause):
        if a==sqlite3.SQLITE_READ:
            t,c=(x or '').casefold(),(y or '').casefold()
            if base not in ('main',None):return sqlite3.SQLITE_DENY
            if readable is not None and (t not in readable or (c and c not in readable[t])):
                return sqlite3.SQLITE_DENY
            reads.add((t,c))
        elif a==sqlite3.SQLITE_FUNCTION:
            f=(y or '').casefold()
            if f in ('load_extension','writefile','readfile','fts3_tokenizer'):return sqlite3.SQLITE_DENY
            if readable is not None and f in ('random','randomblob','sqlite_compileoption_get','sqlite_compileoption_used',
                                              'sqlite_offset','last_insert_rowid','changes','total_changes'):
                return sqlite3.SQLITE_DENY
            fn.add(f)
        elif a not in (sqlite3.SQLITE_RECURSIVE,sqlite3.SQLITE_SELECT):return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    db.set_authorizer(auth)
    deadline=time.monotonic()+4
    db.set_progress_handler(lambda:int(time.monotonic()>deadline),10000)
    try:
        rows=db.execute(sql).fetchmany(10001)
        if len(rows)>10000:
            tally['too_many']+=1
            return None,None
    except (sqlite3.Error,OverflowError,ValueError) as err:
        tally['timeout' if 'interrupted' in str(err) else 'error']+=1
        return None,None
    finally:
        db.set_authorizer(None)
        db.set_progress_handler(None,0)
    return dict(label=canonical(rows),reads=[list(z) for z in sorted(reads)],funcs=sorted(fn)),rows

def schema_for_prompt(r):
    allowed={}
    for g in r['schema_without_content'].split('|'):
        if ':' not in g:continue
        name,cols=g.casefold().split(':',1)
        allowed[name.strip()]={m.group() for c in cols.split(',') if (m:=re.match('[0-9a-z_]+',c.strip()))}
    return allowed

def verify_probe(db,rec,allowed,cache,counts):
    if not rec['extra']:return
    p=rec['probe']
    sql=p['sql']
    if sql not in cache:
        result,rows=execute(db,sql,counts,allowed)
        counts.update(distinct_probes=1,failed_probes=int(rows is None))
        cache[sql]=(result,rows)
    result,rows=cache[sql]
    assert p['failed']==(rows is None),(rec['id'],rec['kind'],p)
    if 'sample_rows' in p:
        assert len(rows or [])==p['sample_rows']
        assert p['digest']==sha(json.dumps(rows,ensure_ascii=False,separators=(',',':')).encode())
    elif rows is not None:
        typed=[[[type(v).__name__,repr(v)] for v in x] for x in rows]
        assert p['digest']==sha(json.dumps(typed,ensure_ascii=False,separators=(',',':')).encode())
        assert len(rows)==p['rows'] and p['reads']==result['reads']
    else:
        assert p['digest'] is None
    counts.update(probe_logs=1)

def verify_version(t):
    archive,i,row,group=t
    counts=Counter(questions=1)
    with zipfile.ZipFile(archive) as z:db,alter=snapshot(z,row)
    allowed=schema_for_prompt(row)
    qrefs=row['query1'],row['query2']
    names=list(row['extra_map'].items())
    assert len(names)==1
    t,mp=names[0]
    dest=[t.casefold(),next(iter(mp.values()))[1].casefold()]
    with closing(db):
        for r in REPAIRS:
            recs=[e for e in group if e['repair']==r]
            assert recs
            queries=list(dict.fromkeys([*qrefs,*[q for e in recs for q in e['queries']]]))
            def batch(observed):
                db.execute('PRAGMA query_only=ON')
                try:
                    if observed:
                        cache={}
                        for rec in recs:verify_probe(db,rec,allowed,cache,counts)
                    results={q:execute(db,q,counts)[0] for q in queries}
                    counts.update(executions=len(results),success=sum(x is not None for x in results.values()))
                    if row['db_id']=='wta_1':counts.update(wta=len(results))
                    return results
                finally:db.execute('PRAGMA query_only=OFF')
            flip=r in ('imputation','deduplication')
            base=batch(not flip)
            db.execute('SAVEPOINT version')
            alter(r)
            new=batch(flip)
            db.execute('ROLLBACK TO version')
            db.execute('RELEASE version')
            states=(new,base) if flip else (base,new)
            refs=[[a[q]['label'] for a in states] for q in qrefs]
            for rec in recs:
                counts['records']+=1
                assert rec['change']==dest and rec['refs']==refs
                assert rec['db']==row['db_id']
                labels=[v for ref in rec['refs'] for v in ref]
                actual=labels[:]
                for q,pair in zip(rec['queries'],rec['table'],strict=True):
                    for j,record in enumerate(pair):
                        check=states[j][q]
                        if check!=record:
                            assert re.search(r"(?i)(?:['\"]now['\"]|\bcurrent_(?:timestamp|date|time)\b)",q),(i,r,q,j,check,record)
                            assert check and record and all(check[k]==record[k] for k in ('reads','funcs'))
                            counts['clock_mismatch']+=1
                        labels.append(record and record['label'])
                        actual.append(check and check['label'])
                if [labels.index(x) for x in labels]!=[actual.index(x) for x in actual]:
                    counts['clock_equality_variation']+=1
    return counts

def audit_sql(refs,groups,workers=6,data=None):
    source(refs,'db-content.zip')
    if data is None:_,data=reconstruct(refs)
    items=defaultdict(list)
    for (_,i,r),rows in groups.items():items[i].extend(rows.values())
    order=sorted(items,key=lambda i:data[i]['db_id']!='wta_1')
    arg=[(refs/'db-content.zip',i,data[i],items[i]) for i in order]
    counts=Counter()
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for record in pool.map(verify_version,arg):counts.update(record)
    return dict(sqlite=sqlite3.sqlite_version,counts=counts)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('refs',type=Path)
    p.add_argument('folders',type=Path,nargs='+')
    p.add_argument('--jobs',type=int,default=6)
    a=p.parse_args()
    print(json.dumps(audit_sql(a.refs,collect(a.folders),a.jobs),indent=2))
