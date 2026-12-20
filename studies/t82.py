"""Fixed logical request stage for the independent two-branch I -> E fragment.

P is the one-row-per-key contract. Both inputs and the optional artifacts
are trusted, immutable and versioned by the snapshot installer. The planner
gets no fixture ID, quality labels, future requests, or per-key row counts.
"""

from dataclasses import dataclass

from t73_catalog import require

PLANS = ("direct", "witness", "keyed", "old", "receipt", "static", "catalog", "online")
ACCESS = ("ready", "rebuild", "absent")
SIDES = ("x", "y")


@dataclass(frozen=True)
class Snapshot:
    version: str
    access: str
    sizes: tuple[int, int]  # public estimates, not used as evidence
    receipt_version: str
    publication_version: str | None


@dataclass(frozen=True)
class Request:
    version: str
    change: str
    goal: str


@dataclass(frozen=True)
class Answer:
    # An empty witness is only returned after establishing full coverage.
    witness: int | None
    missing: int | None = None
    extra: int | None = None

    def sufficient(self, goal):
        return goal == "release" or self.missing is not None

    def validate(self, goal):
        require(self.sufficient(goal), "a counterexample cannot certify counts")
        require(self.witness is None or type(self.witness) is int, "invalid key")
        if self.missing is not None:
            require(
                all(type(v) is int and v >= 0 for v in (self.missing, self.extra)),
                "invalid totals",
            )
            require(
                (self.witness is None) == (self.missing == self.extra == 0),
                "inconsistent evidence",
            )
        else:
            require(
                self.extra is None and self.witness is not None, "incomplete evidence"
            )


def other(s):
    require(s in SIDES, "unbound branch")
    return "y" if s == "x" else "x"


def direct_sql(change, goal):
    # Only the revised SQL, never a mandatory before/after or reference replay.
    q = f"""SELECT p.k,count(a.k) n FROM p LEFT JOIN (
       SELECT p.k FROM p SEMI JOIN {change} USING(k)
       INNER JOIN {other(change)} USING(k)
    ) a USING(k) GROUP BY p.k"""
    if goal == "release":
        return f"SELECT k,n=0 FROM ({q}) t WHERE n<>1 LIMIT 1"
    return f"SELECT {aggregate('n')} FROM ({q}) t"


def witness_sql(change):
    # A missing edited match or nonunit retained multiplicity is sufficient.
    # No assumption of presence in the first branch when the other has >1.
    keep = other(change)
    return f"""(SELECT k, true FROM p ANTI JOIN {change} USING(k) LIMIT 1)
        UNION ALL (SELECT p.k, count(b.k)=0 FROM p LEFT JOIN {keep} b USING(k)
        GROUP BY p.k HAVING count(b.k)<>1 LIMIT 1) LIMIT 1"""


def aggregate(value):
    return f"""min(k) FILTER (WHERE {value}<>1), count(*) FILTER (WHERE {value}=0),
        coalesce(sum(greatest({value}-1,0)),0)"""


def joint_sql(side=None, rebuild=False):
    """Produce a compact joint sufficient statistic. Does not need a next goal."""
    if side is None:
        pair = """SELECT p.k,coalesce(cx,0) AS a,coalesce(cy,0) AS b
              FROM p LEFT JOIN (SELECT k,count(*) cx FROM x GROUP BY k) xx USING(k)
                     LEFT JOIN (SELECT k,count(*) cy FROM y GROUP BY k) yy USING(k)"""
        body = f"""SELECT k, if(a=0,0,b) AS post_x, if(b=0,0,a) AS post_y
                 FROM ({pair}) t"""
    else:
        # When m=0 both revised outputs are zero even if one branch was nonempty.
        # When m=1 both are one. Only m>1 calls for a count from one input.
        old = (
            """SELECT p.k,coalesce(m,0) AS m FROM p LEFT JOIN (
            SELECT k,count(*) AS m FROM p INNER JOIN x USING(k) INNER JOIN y USING(k)
            GROUP BY k) t USING(k)"""
            if rebuild
            else "SELECT k,m FROM publication"
        )
        body = f"""WITH prior AS MATERIALIZED ({old}),
            counts AS (
              SELECT s.k,count(*) AS n FROM {side} s SEMI JOIN
              (SELECT k FROM prior WHERE m>1) q USING(k) GROUP BY s.k
            )
            SELECT k, CASE WHEN m IN (0,1) THEN m
               WHEN m>1 AND n>0 AND m%n=0 THEN m//n
               ELSE error('incompatible publication') END AS post_{side},
               if(m<=1,m,n) AS post_{other(side)}
            FROM prior LEFT JOIN counts USING(k)"""
    return f"SELECT {aggregate('post_x')},{aggregate('post_y')} FROM ({body}) evidence"


class Session:
    def __init__(self, plan, meta, execute):
        require(plan in PLANS and meta.access in ACCESS, "unsupported plan or mode")
        require(meta.version and meta.receipt_version == meta.version, "stale receipt")
        require(
            meta.publication_version
            == (meta.version if meta.access == "ready" else None),
            "wrong publication version",
        )
        self.plan, self.meta, self.execute = plan, meta, execute
        self.facts = {}
        self.probed = False

    def _probe(self):
        rows = self.execute("receipt", "SELECT k,xn,yn FROM receipt")
        require(len(rows) == 1, "missing or duplicate receipt")
        k, x, y = rows[0]
        require(
            type(k) is int and all(type(z) is int and z >= 0 for z in (x, y)),
            "invalid receipt",
        )
        for side, count in (("x", y if x else 0), ("y", x if y else 0)):
            if count != 1:
                self.facts[side] = Answer(k)
        self.probed = True

    def _direct(self, change, goal):
        if self.plan == "witness" and goal == "release":
            rows = self.execute("witness", witness_sql(change))
        else:
            rows = self.execute("direct_" + goal, direct_sql(change, goal))
        if goal == "audit":
            require(len(rows) == 1, "incomplete summary")
            self.facts[change] = Answer(*rows[0])
        elif not rows:
            self.facts[change] = Answer(None, 0, 0)
        else:
            require(len(rows) == 1, "not a single counterexample")
            k, zero = rows[0]
            self.facts[change] = Answer(k)
            # A zero here is a proof about *both* hypothetical edits.
            if zero and other(change) not in self.facts:
                self.facts[other(change)] = Answer(k)

    def _joint(self, change):
        side = None
        rebuild = self.plan == "old" and self.meta.access == "rebuild"
        if self.plan in ("old", "static") and (self.meta.access == "ready" or rebuild):
            side = other(change)
        if self.plan in ("catalog", "online") and self.meta.access == "ready":
            side = "x" if self.meta.sizes[0] <= self.meta.sizes[1] else "y"
        tag = "keyed" if side is None else ("rebuild_" if rebuild else "prior_") + side
        rows = self.execute(tag, joint_sql(side, rebuild))
        require(len(rows) == 1 and len(rows[0]) == 6, "incomplete joint summary")
        for side, values in zip(SIDES, (rows[0][:3], rows[0][3:]), strict=True):
            answer = Answer(*values)
            answer.validate("audit")
            self.facts[side] = answer

    def ask(self, request):
        s, g = request.change, request.goal
        require(
            self.meta.version == request.version
            and s in SIDES
            and g in ("release", "audit"),
            "wrong snapshot or request",
        )
        if (
            self.plan in ("receipt", "static", "online")
            and g == "release"
            and s not in self.facts
            and not self.probed
        ):
            self._probe()
        if s not in self.facts or not self.facts[s].sufficient(g):
            if self.plan in ("direct", "witness"):
                self._direct(s, g)
            else:
                self._joint(s)
        answer = self.facts[s]
        answer.validate(g)
        return answer
