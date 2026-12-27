"""One charged read-only probe on the observed snapshot."""
import hashlib,json,re,sqlite3,time
def canonical_value(v):
    return [type(v).__name__,repr(v)]
def fingerprint(rows):
    return None if rows is None else hashlib.sha256(json.dumps([[canonical_value(v) for v in x] for x in rows],separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
def visible(schema):
    ret={}
    for term in schema.split('|'):
        if ':' not in term:continue
        name,cols=term.split(':',1)
        # A few public schema snippets append a space and a value to an identifier.
        ret[name.strip().casefold()]={m.group() for c in cols.split(',')
                                    if (m:=re.match(r'[a-z0-9_]+',c.strip().casefold()))}
    return ret
def probe(cx,schema,sql,log):
    """Hide all columns outside the prompt. Explicit PRAGMAs and non-SELECT actions are forbidden."""
    if log:raise ValueError('only one paid probe is permitted')
    log.update(sql=sql,failed=True,rows=0,digest=None)
    if not isinstance(sql,str) or len(sql)>65536 or not re.match(r'^\s*(?:SELECT|WITH)\b',sql,re.I):
        log['reason']='bad statement'
        return None
    cols=visible(schema)
    reads=set()
    def auth(a,x,y,db,trigger):
        if a==sqlite3.SQLITE_READ:
            table=(x or '').casefold();column=(y or '').casefold()
            if db not in ('main',None) or table not in cols or (column and column not in cols[table]):return sqlite3.SQLITE_DENY
            reads.add((table,column))
        elif a==sqlite3.SQLITE_FUNCTION:
            if (y or '').casefold() in {'load_extension','writefile','readfile','fts3_tokenizer','random','randomblob','sqlite_compileoption_get','sqlite_compileoption_used','sqlite_offset','last_insert_rowid','changes','total_changes'}:return sqlite3.SQLITE_DENY
        elif a not in (sqlite3.SQLITE_SELECT,sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    end=time.monotonic()+4
    cx.execute('pragma query_only=ON')
    cx.set_progress_handler(lambda:int(time.monotonic()>end),10000)
    cx.set_authorizer(auth)
    try:
        rows=cx.execute(sql).fetchmany(10001)
        if len(rows)>10000:
            log['reason']='too many rows'
            return None
        log.update(failed=False,rows=len(rows),digest=fingerprint(rows))
        return rows
    except (sqlite3.Error,OverflowError,ValueError) as err:
        log['reason']=str(err)
        return None
    finally:
        cx.set_authorizer(None)
        cx.set_progress_handler(None,0)
        cx.execute('pragma query_only=OFF')
        log['reads']=sorted(reads)
