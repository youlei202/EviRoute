"""Common access API. The host owns this object, only query/source are exposed."""

from copy import deepcopy
from hashlib import sha256
from time import perf_counter_ns

from step4_readonly import encode

limits = {
    "tools": 8,
    "model_calls": 9,
    "context": 65536,
    "generated": 32768,
    "per_turn": 8192,
    "rows": 100,
    "reply_tokens": 2048,
}


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def bounded(n, upper=None):
    return type(n) is int and n >= 0 and (upper is None or n <= upper)


def valid_digest(x):
    return type(x) is str and len(x) == 64 and all(ch in "0123456789abcdef" for ch in x)


def wire_digest(text):
    return sha256(text.encode()).hexdigest()


def _count(count, text):
    n = count(text)
    require(bounded(n) and n > 0, "invalid token counter")
    return n


def _payload(fid, n, s):
    return {"ok": True, "file": fid, "page": n, "text": s}


class Book:
    """Read only from a host-supplied, audited public mapping. One-based IDs."""

    def __init__(self, files, counters):
        require(len(counters) == 2, "count both model tokenizers")
        self._pages = {}
        self._index = []
        for fid, (name, text) in enumerate(sorted(files.items()), 1):
            require(
                type(name) is str
                and type(text) is str
                and not set(name) & {"\\", "\x00"}
                and not set(name.split("/")) & {".", "..", ""},
                "unsafe source name",
            )
            chunks = []
            pos = 0
            while pos < len(text) or not chunks:
                n = len(chunks) + 1
                lo = min(len(text), pos + 1)
                hi = min(len(text), pos + 8192)

                def fits(end, fid=fid, n=n, text=text, pos=pos):
                    wire = encode(_payload(fid, n, text[pos:end]))
                    return all(
                        _count(c, wire) <= limits["reply_tokens"] for c in counters
                    )

                require(fits(lo), "source envelope too large")
                if fits(hi):
                    lo = hi
                while hi - lo > 1:
                    mid = (lo + hi) // 2
                    if fits(mid):
                        lo = mid
                    else:
                        hi = mid
                chunks.append(text[pos:lo])
                self._pages[fid, n] = chunks[-1]
                pos = lo
            require("".join(chunks) == text, "source corruption")
            self._index.append(
                {
                    "file": fid,
                    "name": name,
                    "pages": len(chunks),
                    "sha256": wire_digest(text),
                }
            )

    @property
    def index(self):
        return deepcopy(self._index)

    @property
    def directory(self):
        """Compact neutral model input. Full per-file hashes stay with the evaluator."""
        return {
            "columns": ["file", "name", "pages"],
            "files": [[x["file"], x["name"], x["pages"]] for x in self._index],
        }

    def page(self, fid, n):
        if type(fid) is int and type(n) is int and (fid, n) in self._pages:
            return _payload(fid, n, self._pages[fid, n])
        return {"ok": False, "error": "unknown file or page"}


class SessionLimit(Exception):
    pass


class Access:
    """One slot per call, including invalid requests and repeated pages."""

    def __init__(self, db, book, count):
        self._db = db
        self._book = book
        self._count = count
        self.events = []

    def query(self, sql, *, actor="model"):
        return self._read("sql", actor, {"sql": sql}, lambda: self._db.query(sql))

    def source(self, fid, n, *, actor="model"):
        def fetch():
            if self._book is None:
                return {"ok": False, "error": "no additional files"}
            return self._book.page(fid, n)

        return self._read("source", actor, {"file": fid, "page": n}, fetch)

    def _read(self, kind, actor, request, fetch):
        if len(self.events) >= limits["tools"]:
            raise SessionLimit
        require(actor in ("model", "compiler"), "tool caller")
        start = perf_counter_ns()
        event = {
            "id": len(self.events) + 1,
            "kind": kind,
            "actor": actor,
            "request_sha256": wire_digest("invalid request"),
            "reply_sha256": None,
            "ok": False,
            "rows": 0,
            "reply_tokens": 0,
            "reply_bytes": 0,
            "truncated": False,
        }
        self.events.append(event)
        try:
            event["request_sha256"] = wire_digest(encode(request))
            result = fetch()
            wire = encode(result)
            n = _count(self._count, wire)
            require(n <= limits["reply_tokens"], "oversize reply")
            require(len(result.get("rows", [])) <= limits["rows"], "excess rows")
            event.update(
                ok=result["ok"],
                truncated=result.get("truncated", False),
                rows=len(result.get("rows", [])),
                reply_tokens=n,
                reply_bytes=len(wire.encode()),
                reply_sha256=wire_digest(wire),
            )
            return result
        finally:
            event["cost_ns"] = perf_counter_ns() - start


def counters_for(events):
    return {
        "source": sum(e["kind"] == "source" for e in events),
        "sql": sum(e["kind"] == "sql" for e in events),
        "failed": sum(not e["ok"] for e in events),
        "truncated": sum(e["truncated"] for e in events),
        "reply_bytes": sum(e["reply_bytes"] for e in events),
        "reply_tokens": sum(e["reply_tokens"] for e in events),
        "tool_ns": sum(e["cost_ns"] for e in events),
    }


def validate_events(events):
    require(type(events) is list and len(events) <= limits["tools"], "total tool calls")
    for n, e in enumerate(events, 1):
        require(
            type(e) is dict
            and set(e)
            == {
                "id",
                "kind",
                "actor",
                "request_sha256",
                "reply_sha256",
                "ok",
                "rows",
                "reply_tokens",
                "reply_bytes",
                "truncated",
                "cost_ns",
            },
            "unexpected event fields",
        )
        require(type(e["id"]) is int and e["id"] == n, "tool order")
        require(
            e["kind"] in ("sql", "source") and e["actor"] in ("model", "compiler"),
            "tool identity",
        )
        require(type(e["ok"]) is bool and type(e["truncated"]) is bool, "tool status")
        require(
            bounded(e["rows"], limits["rows"])
            and bounded(e["reply_tokens"], limits["reply_tokens"]),
            "result budget",
        )
        require(bounded(e["cost_ns"]) and bounded(e["reply_bytes"]), "cost")
        require(valid_digest(e["request_sha256"]), "request digest")
        if e["reply_sha256"] is None:
            require(
                not e["ok"]
                and not e["truncated"]
                and e["reply_bytes"] == e["reply_tokens"] == 0,
                "failed call",
            )
        else:
            require(
                valid_digest(e["reply_sha256"])
                and min(e["reply_bytes"], e["reply_tokens"]) > 0,
                "reply",
            )
        if e["kind"] == "source" or not e["ok"]:
            require(e["rows"] == 0, "no rows")
        if e["kind"] == "source":
            require(not e["truncated"], "source page split")
    return counters_for(events)
