"""T8.10.0. Hand-derived counts and results against the public replay oracle."""

import json
import unittest

import duckdb
from t810_check import check_detail, verify
from t810_plans import execute, preaggregate
from t810_usage import check_trial, report
from t893b import attest
from t893b_inputs import OUT, Task

TASK = Task(
    """WITH keep AS (SELECT * FROM p WHERE active)
    SELECT a.id,a.line FROM src a
    INNER JOIN keep b ON a.x=b.x
    LEFT JOIN q c ON a.y=c.y""",
    "src",
    ("id", "line"),
)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.db = duckdb.connect(config={"threads": 1, "enable_external_access": False})
        self.addCleanup(self.db.close)
        self.db.execute("""
            CREATE TABLE src(id VARCHAR,line INTEGER,x INTEGER,y INTEGER);
            CREATE TABLE p(x INTEGER,active BOOLEAN);
            CREATE TABLE q(y INTEGER);
            INSERT INTO p VALUES (1,true),(1,true),(2,true),(2,false),(NULL,true);
            INSERT INTO q VALUES (1),(1),(1),(NULL);
        """)

    def test_every_plan_has_complete_evidence_even_with_empty_roster(self):
        for plan in ("preagg", "replay", "row", "group"):
            report = execute(self.db, TASK, plan, 0)
            self.assertEqual([r["after"] for r in report.values()], [[0, 0]] * 3)
            self.assertTrue(all(r["pass"] for r in report.values()))

    def test_recovery_can_also_introduce_duplicates(self):
        self.db.execute("""INSERT INTO src VALUES
            ('a',1,NULL,1),('a',2,2,NULL),('b',1,2,NULL),('b',2,1,1)""")
        # The same missing key now produces three rows. The last key always yields six.
        n = attest(self.db, TASK.roster, TASK.keys)
        for plan in ("preagg", "replay", "row", "group"):
            report = execute(self.db, TASK, plan, n)
            self.assertEqual(
                [v["after"] for v in report.values()], [[1, 5], [0, 7], [3, 5]]
            )
            self.assertEqual(list(report.values())[1]["introduced"], [0, 2])
        self.assertEqual(
            len(self.db.extract_statements(preaggregate(TASK.compile()))), 1
        )

    def test_equal_totals_can_hide_key_swaps(self):
        self.db.execute("INSERT INTO src VALUES ('a',1,1,0),('a',2,0,0)")
        rows = self.db.execute(preaggregate(TASK.compile(), detail=True)).fetchall()
        self.assertCountEqual(
            rows,
            [
                (0, "a", 1, 2),
                (0, "a", 2, 0),
                (1, "a", 1, 2),
                (1, "a", 2, 1),
                (2, "a", 1, 0),
                (2, "a", 2, 0),
            ],
        )

    def test_reject_dependency_and_incompatible_types(self):
        bad = Task(TASK.text.replace("a.y=c.y", "b.x=c.y"), TASK.roster, TASK.keys)
        with self.assertRaises(ValueError):
            execute(self.db, bad, "preagg", 0)
        self.db.execute("ALTER TABLE q ALTER COLUMN y TYPE VARCHAR")
        with self.assertRaises(ValueError):
            execute(self.db, TASK, "preagg", 0)

    def test_no_unregistered_plan_fallback(self):
        with self.assertRaises(ValueError):
            execute(self.db, TASK, "rule", 0)

    def test_ledger_rejects_wrong_key_despite_correct_missing_and_extra(self):
        self.db.execute("INSERT INTO src VALUES ('a',1,1,0),('a',2,0,0)")
        self.db.execute("""CREATE TEMP TABLE ref_ledger AS
            SELECT 'a' AS id,1 AS line,2 AS m0,2 AS m1,0 AS m2
            UNION ALL SELECT 'a',2,0,1,0""")
        detail = """SELECT * FROM (VALUES (0,'a',1,0),(0,'a',2,2),
            (1,'a',1,2),(1,'a',2,1),(2,'a',1,0),(2,'a',2,0)) AS t(candidate,b0,b1,m)"""
        with self.assertRaises(ValueError):
            check_detail(self.db, TASK.compile(), 2, detail)

    def test_full_check_covers_zeroes_and_empty_input(self):
        result = verify(self.db, TASK, 0)
        self.assertEqual(result["counts_verified"], 0)
        self.db.execute("INSERT INTO src VALUES ('a',1,1,0),('a',2,0,0)")
        result = verify(self.db, TASK, 2)
        self.assertEqual(result["counts_verified"], 6)
        self.assertEqual(result["receipt"]["current"]["after"], [1, 1])


class UsageTests(unittest.TestCase):
    def test_a_request_with_zero_evidence_does_not_count_as_an_execution(self):
        r = report()
        self.assertEqual(r["main"]["oss/C"]["ran"], 5)
        self.assertEqual(r["main"]["oss/C"]["rejected_requests"], 40)
        self.assertEqual(r["main"]["q36/D"]["ran"], 9)
        self.assertEqual(r["supplement"]["oss/C"]["ran"], 9)
        self.assertEqual(
            r["given_v1"]["needs_database"],
            {"explore": 2, "version_replay": 4, "witness": 4},
        )
        self.assertEqual(r["timing"]["initial"]["main"], 459)

    def test_reject_wrong_implementation_even_if_outputs_are_equal(self):
        root = OUT.parent
        case = json.loads((root / "t810/checks.json").read_bytes())["states"]["beans.2"]
        trial = json.loads((root / "t893c/trials/q36-beans.2-C.json").read_bytes())
        other = json.loads((root / "t893c/trials/q36-beans.2-D.json").read_bytes())
        self.assertEqual(
            trial["steps"][0]["reply"]["rows"], other["steps"][0]["reply"]["rows"]
        )
        trial["steps"][0]["host"]["sql"] = other["steps"][0]["host"]["sql"]
        with self.assertRaises(ValueError):
            check_trial(trial, case)
