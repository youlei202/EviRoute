"""Independent retrospective incident check. No health inference or geographic extrapolation."""
import csv
import hashlib
import io
import json
from pathlib import Path
import tempfile
import urllib.request
import sqlite3
from cases import ROOT,execute

REVS={"bb":"bb081606a5f1f20c5cb1b2f951b6ef9a9d1a27e6",
      "59":"59d789f4ac4969e8bbbe2eb8be86caa1d7046810"}
SERIES="time_series_covid19_confirmed_global.csv"
HASHES="""afce95846494e0e6b7fb742e9db7ad6099cc9f60e6a9ba268b6dbb47605da844  59-12-01-2021.csv
41db88b0bdc84dc1c3817b992eb5fb2817581ebf02bdca7a156def35313b4441  59-12-02-2021.csv
44e8802d8b06ef45d097a136db31cba6f4f4e98de51406f07041bd417da5e1bc  59-12-03-2021.csv
45df72d9699a996b8711460831b80f0cfbdec18b6eafc6aa698f0278bc418201  59-Errata.csv
5c5e647f33146244bdf983c4804424308917240f125ef37a16655e050a24a220  59-time_series_covid19_confirmed_global.csv
afce95846494e0e6b7fb742e9db7ad6099cc9f60e6a9ba268b6dbb47605da844  bb-12-01-2021.csv
0dfc61dff730ca0d9a561d7c0bfcc7f301909cf5f7abdc7efc5b4ca581461e0e  bb-12-02-2021.csv
44e8802d8b06ef45d097a136db31cba6f4f4e98de51406f07041bd417da5e1bc  bb-12-03-2021.csv
0ab4bd8f6cbf948a748e583e52a3242d2538d13a00782ca019789e4fcca4332b  bb-Errata.csv
b31a41a29b3e1dfd5ed80e853edc709c55b6951326174e11ebfea899ecfaf73c  bb-time_series_covid19_confirmed_global.csv"""
PLACE="Korea, South"
DAYS=[1,2,3]
def fetch(cache):
    cache.mkdir(parents=True,exist_ok=True)
    raw={}
    for line in HASHES.splitlines():
        digest,name=line.split()
        rev,filename=name.split("-",1)
        folder="csse_covid_19_"+("daily_reports" if filename.startswith("12-") else "time_series")
        url=f"https://raw.githubusercontent.com/CSSEGISandData/COVID-19/{REVS[rev]}/csse_covid_19_data/{folder}/{filename}"
        p=cache/name
        if not p.exists():
            blob=urllib.request.urlopen(url,timeout=60).read()
            assert hashlib.sha256(blob).hexdigest()==digest
            p.write_bytes(blob)
        blob=p.read_bytes()
        assert hashlib.sha256(blob).hexdigest()==digest
        raw[rev,filename]=list(csv.DictReader(io.StringIO(blob.decode("utf-8-sig"),newline="")))
    return raw

def main(cache):
    raw=fetch(cache)
    db=sqlite3.connect(":memory:",cached_statements=0)
    db.executescript("""
    CREATE TABLE d(v TEXT,k TEXT,day INTEGER,record INTEGER,n INTEGER);
    CREATE TABLE s(v TEXT,k TEXT,day INTEGER,record INTEGER,n INTEGER);
    CREATE TABLE e(v TEXT,k TEXT,day TEXT,f TEXT,record INTEGER,previous INTEGER,revised INTEGER,updated TEXT);
    CREATE INDEX dx ON d(v,k,day);
    CREATE INDEX sx ON s(v,k,day);
    CREATE INDEX ex ON e(v,k,day,f);
    """)
    for rev in REVS:
        db.executemany("INSERT INTO d VALUES(?,?,?,?,?)",(
            (rev,z["Combined_Key"],day,i,z["Confirmed"]) for day in DAYS for i,z in
            enumerate(raw[rev,f"12-{day:02d}-2021.csv"],1)))
        db.executemany("INSERT INTO s VALUES(?,?,?,?,?)",(
            (rev,(",".join([z["Province/State"],z["Country/Region"]])).lstrip(","),day,i,z[f"12/{day}/21"])
            for i,z in enumerate(raw[rev,SERIES],1) for day in DAYS))
        db.executemany("INSERT INTO e VALUES(?,?,?,?,?,?,?,?)",(
            (rev,z["Location"],z["Field Updated"],z["File"],i,z["Old"],z["New"],z["Update Date"])
            for i,z in enumerate(raw[rev,"Errata.csv"],1)))
    db.commit()
    db.execute("PRAGMA query_only=ON")
    # Only the region and dates provided in the public report. Never filter on the corrected value.
    sql="""SELECT d.day,d.record,d.n,s.record,s.n,e.record,e.previous,e.revised,e.updated
           FROM d JOIN s USING(v,k,day)
           LEFT JOIN e ON e.v=d.v AND e.k=d.k AND e.day=printf('12/%02d/2021',d.day) AND e.f=?
           WHERE d.v=? AND d.k=? AND d.day BETWEEN 1 AND 3 ORDER BY d.day"""
    result={}
    for rev in REVS:
        records,cost=execute(db,sql,(SERIES,rev,PLACE))
        steps=[execute(db,q,(rev,))[1] for q in ["SELECT * FROM d WHERE v=?","SELECT * FROM s WHERE v=?","SELECT * FROM e WHERE v=?"]]
        assert [x[0] for x in records]==DAYS
        for day,i,x,j,y,k,a,b,t in records:
            dr=raw[rev,f"12-{day:02d}-2021.csv"][i-1]
            sr=raw[rev,SERIES][j-1]
            assert x==y==int(dr["Confirmed"])==int(sr[f"12/{day}/21"])
            assert dr["Combined_Key"]==sr["Country/Region"]==PLACE
            if k:
                err=raw[rev,"Errata.csv"][k-1]
                assert err["Location"]==PLACE and err["Field Updated"]==f"12/{day:02d}/2021"
                assert (a,b,t)==(int(err["Old"]),int(err["New"]),err["Update Date"])
        result[rev]=dict(rows=records,callbacks=cost,broad_read_callbacks=sum(steps))
    old,new=result["bb"]["rows"],result["59"]["rows"]
    assert not any(z[5] for z in old) and [z[0] for z in new if z[5]]==[2]
    before=[z[2] for z in old]
    assert before[0]==before[1] and before[2]>before[1] and before[1]==new[1][6]
    after=before[:]
    after[1]=new[1][7]
    assert after==[z[2] for z in new] and after[0]<after[1]<after[2]
    result.update(commits=REVS,query=sql,region=PLACE,issue=5189,patch=5258,unit="SQLite progress callbacks",
                  total_fixed_cost=sum(q["callbacks"] for q in result.values()),
                  columns="day,daily_row,daily_val,series_row,series_val,erratum_row,old,new,updated")
    (ROOT/"historic.json").write_text(json.dumps(result,indent=2)+"\n")

if __name__=="__main__":main(Path(tempfile.gettempdir())/"eviroute-public-issue-5189")
