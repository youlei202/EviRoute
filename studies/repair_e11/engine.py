"""SQLite instrumentation shared with the separate scorer. No algorithm changes."""
import hashlib, json, sqlite3, sys, time
from collections import Counter
from pathlib import Path
from prepare import dbpath, HERE, S, sha

sys.path[:0]=[str(S/x) for x in ('repair_revision','repair_evaluation','repair_literature','repair_audit')]
from common import check, dump, lines
from execution import execute
from fixtures import canonical

LOCK=json.loads((HERE/'workload.json').read_text())
def rows(work,name):
    f=work/(name+'.jsonl')
    assert sha(f.read_bytes())==LOCK[name+'_sha']
    data=list(map(json.loads,f.read_text().splitlines()))
    assert [r['id'] for r in data]==list(range(LOCK['n']))
    return data

def open_db(work,name):
    path=dbpath(work,name)
    assert hashlib.file_digest(path.open('rb'),'sha256').hexdigest()==LOCK['dbs'][name]['db_sha']
    con=sqlite3.connect(path.resolve().as_uri()+'?mode=ro&immutable=1',uri=True,cached_statements=0)
    con.execute('PRAGMA trusted_schema=OFF')
    con.execute('PRAGMA query_only=ON')
    con.execute('PRAGMA temp_store=MEMORY')
    con.execute('SELECT name FROM sqlite_schema').fetchall()
    return con

class Meter:
    """Preserve the frozen timeout callbacks and count calls on the actual measured path."""
    def __init__(self,db):
        self.db=db
        self.ticks=self.fetched=0
        self.names=()
    def __getattr__(self,key):
        return getattr(self.db,key)
    def set_progress_handler(self,fn,interval):
        if fn is None:
            self.db.set_progress_handler(None,0)
            return
        assert interval==10000
        def count():
            self.ticks+=1
            return fn()
        self.db.set_progress_handler(count,interval)
    def execute(self,sql):
        cur=self.db.execute(sql)
        if cur.description is None:return cur
        self.names=tuple(c[0] for c in cur.description)
        self.cursor=cur
        return self
    def fetchmany(self,n):
        data=self.cursor.fetchmany(n)
        self.fetched+=len(data)
        return data

def run_query(cx,sql):
    meter=Meter(cx)
    tally=Counter()
    result,data=execute(meter,sql,tally)
    info=dict(label=None if result is None else result['label'],failure=next(iter(tally),None),
              rows=meter.fetched,ticks=meter.ticks)
    return info,None if result is None else (data,meter.names)

def order_hash(table):
    if table is None:return None
    return sha(repr(tuple(tuple((type(x).__name__,repr(x)) for x in r) for r in table[0])).encode())
