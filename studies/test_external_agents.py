"""CPU interface checks. No registered requests are executed. No model client."""

import json
import tempfile
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

import duckdb
import external_agents as ext
import phase5_rq1_prepare as design
from phase5_agent_run import READ_ONLY
from phase5_agent_score import Reader, classify
from step4_readonly import encode

core = ext.core
REQUEST = core.Request(
    "report",
    "SELECT p.depot, p.unit FROM Parcels p INNER JOIN Zones z ON p.zone = z.code",
    "Parcels",
    ("depot", "unit"),
)
TRUTH = {"receipt": {"current": {"after": [1, 0]}, "1:left": {"after": [0, 0]}}}
COUNTS = (
    "SELECT {i} AS variant, (SELECT count(*) FROM Parcels) - "
    "count(DISTINCT (p.depot, p.unit)) AS missing, count(*) - "
    "count(DISTINCT (p.depot, p.unit)) AS extra FROM Parcels p "
    "{join} JOIN Zones z ON p.zone=z.code"
)
CUR = COUNTS.format(i=0, join="INNER")
ALT = COUNTS.format(i=1, join="LEFT")
BOTH = CUR + " UNION ALL " + ALT
ASK = {"ask_sql": {"question": "Check all versions.", "schema_info": "See report."}}
SQL = {"sql": BOTH}
SECRET = "host-only-sentinel"


def local(sql=BOTH):
    return {"local_sql": {"purpose": "check coverage", "sql": sql}}


def finding(*ids):
    return {"finding": {"answer": "Observed in this assignment.", "sources": list(ids)}}


def submit(*ids, decision="change", valid=(1,)):
    return {"submit": {"decision": decision, "valid": list(valid), "citations": list(ids)}}


class Script:
    """Stand-in for serve(packet). Usage figures are injected for boundary tests."""

    def __init__(self, actions, used=50, ctx=500):
        self.actions = iter(actions)
        self.packets = []
        self.used, self.ctx = used, ctx

    def __call__(self, packet):
        self.packets.append(packet)
        action = next(self.actions)
        body = packet["body"]
        cap = min(body["max_tokens"], 65536 - self.ctx)
        n = min(cap, self.used)
        text = action if isinstance(action, str) else json.dumps(action)
        return {
            "address": core.base.digest(packet),
            "count": self.ctx,
            "limit": cap,
            "finish": "stop" if action is not None else "length",
            "content": text if action is not None else None,
            "usage": {
                "prompt_tokens": self.ctx,
                "completion_tokens": n,
                "total_tokens": self.ctx + n,
            },
            "elapsed_ns": 1,
        }


class AdapterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.count = staticmethod(core.base.setup())
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        path = Path(temp.name) / "parcels.duckdb"
        with duckdb.connect(str(path)) as db:
            db.execute("CREATE TABLE Parcels(depot INT, unit INT, zone INT, payload VARCHAR)")
            db.execute(
                "INSERT INTO Parcels VALUES (1,1,10,repeat('detail ',3000)),"
                "(1,2,20,'short'),(2,1,10,'short')"
            )
            db.execute("CREATE TABLE Zones(code INT)")
            db.execute("INSERT INTO Zones VALUES (10)")
        cls.db = duckdb.connect(str(path), read_only=True, config=READ_ONLY)
        cls.addClassCleanup(cls.db.close)
        cls.db.execute("SET lock_configuration=true")
        cls.info = core.visible(cls.db, REQUEST)

    def run_case(self, arm, script, model=core.MODELS[0], seed=11, entry=REQUEST):
        return ext.investigate(
            self.db,
            entry,
            arm=arm,
            model=model,
            seed=seed,
            slot=SECRET,
            call=script,
            count=self.count,
        )

    def simulate(self, arm, actions, **kwargs):
        script = Script(actions, **kwargs)
        trace = self.run_case(arm, script)
        self.assertEqual(len(trace["steps"]), len(script.packets))
        self.assertEqual(trace["paid"], sum(s.get("paid", 0) for s in trace["steps"]))
        self.assertEqual(
            trace["generated"],
            sum(s["model"]["usage"]["completion_tokens"] for s in trace["steps"]),
        )
        self.assertEqual(
            [s["id"] for s in trace["steps"] if "id" in s],
            list(range(1, 1 + sum("id" in s for s in trace["steps"]))),
        )
        return trace, [p["body"]["messages"] for p in script.packets]

    def grade(self, trace):
        reader = Reader(
            {"text": REQUEST.text, "roster": REQUEST.roster, "keys": REQUEST.keys},
            self.info["tables"],
        )
        return classify(trace, TRUTH, reader)

    def test_design_and_pairs(self):
        design.check()
        self.assertEqual(
            core.check(), "1e2535ea542e45965f748a9a274e307061040b7c4fa802d4d0344d454b79f06b"
        )
        spec = design.read(design.DESIGN / "protocol.json")
        self.assertEqual(spec["agent"]["limits"], dict(ext.limits, sql_seconds=core.SECONDS))
        self.assertEqual(list(core.SEEDS), spec["seeds"])
        self.assertEqual(set(core.MODELS), set(spec["models"]))
        self.assertEqual(
            self.db.execute("SELECT current_setting('enable_external_access')").fetchone(), (False,)
        )
        self.assertEqual(
            self.db.execute("SELECT current_setting('lock_configuration')").fetchone(), (True,)
        )
        tasks = design.rows("agent.csv")
        self.assertEqual(len(tasks), 552)
        self.assertEqual(len({t["slot"] for t in tasks}), 552)
        pairs = {
            (panel, state, model, str(seed))
            for panel in ("main", "sensitivity")
            for state, model, seed in product(spec["corpora"][panel], core.MODELS, core.SEEDS)
        }
        for arm in "ABCD":
            self.assertEqual(
                {(t["panel"], t["state"], t["model"], t["seed"]) for t in tasks if t["arm"] == arm},
                pairs,
            )
        self.assertEqual(len(pairs), 138)
        self.assertEqual(sum(k[0] == "main" for k in pairs), 54)
        self.assertEqual(len(set(product(pairs, ext.ARMS))), 276)
        for name in core.MODELS:
            self.assertEqual(core.PROFILES[name.lower()], spec["models"][name]["profile"])

    def test_wire_and_score_parity(self):
        # The real frozen B controller and both adaptations see the same
        # artificial report and execute the same analyst-written SQL.
        for model, seed in product(core.MODELS, core.SEEDS):
            ref = core.investigate(
                self.db,
                REQUEST,
                arm="B",
                model=model,
                seed=seed,
                slot=SECRET,
                call=Script([SQL, submit(1)]),
                count=self.count,
            )
            self.assertTrue(self.grade(ref)["lower"]["Y"])
            for arm, actions in (
                ("spider_lite", [local(), submit(1)]),
                ("thucy", [ASK, SQL, finding(1), submit(1)]),
            ):
                script = Script(actions)
                tr = self.run_case(arm, script, model, seed)
                self.assertEqual(tr["input_sha256"], ref["input_sha256"])
                self.assertEqual(tr["setup_reads"], 1)
                self.assertEqual(tr["paid"], ref["paid"])
                self.assertEqual(tr["forwarded"], [1])
                (observed,) = [s for s in tr["steps"] if "id" in s]
                self.assertEqual(observed["reply"], ref["steps"][0]["reply"])
                self.assertEqual(self.grade(tr)["lower"], self.grade(ref)["lower"])
                for packet in script.packets:
                    b = packet["body"]
                    self.assertEqual((b["model"], b["seed"]), (model, seed))
                    self.assertIn(encode(self.info), b["messages"][1]["content"])
                    self.assertNotIn(SECRET, encode(b))
                    self.assertNotIn(core.base.STRONG, b["messages"][0]["content"])
                    self.assertNotIn("explore", encode(b["structured_outputs"]))
                    self.assertEqual(b["max_tokens"], 8192)
                self.assertEqual(len({p["slot"] for p in script.packets}), len(actions))

    def test_spider_error_history_and_correction(self):
        tr, ctx = self.simulate(
            "spider_lite", [local("SELECT bad FROM Parcels"), local(), submit(2)]
        )
        self.assertEqual(tr["paid"], 2)
        self.assertIn("bad", ctx[1][-1]["content"])
        self.assertTrue(self.grade(tr)["lower"]["Y"])
        self.assertFalse(self.grade(tr)["lower"]["first"])

    def test_spider_repeat_policy(self):
        tr, ctx = self.simulate("spider_lite", [local()] * 3)
        self.assertEqual(tr["stop"], "repeated_action")
        self.assertEqual(tr["paid"], 3)
        self.assertEqual(sum("id" in s for s in tr["steps"]), 1)
        self.assertIn("blocked", ctx[2][-1]["content"])
        self.assertFalse(self.grade(tr)["upper"]["Y"])
        tr, _ = self.simulate("spider_lite", [None, "{}", "[]", "invalid"])
        self.assertEqual((tr["stop"], tr["paid"], tr["generated"]), ("parse_limit", 0, 200))

    def test_all_four_roles_and_repair(self):
        actions = [
            {"survey": "What is available?"},
            {"report": "One source."},
            {"schema": "What key?"},
            {"report": "depot, unit"},
            ASK,
            {"sql": "SELECT bad FROM Parcels"},
            SQL,
            finding(2),
            submit(2),
        ]
        tr, ctx = self.simulate("thucy", actions)
        self.assertEqual(
            [x["role"] for x in tr["steps"]],
            [
                "verifier",
                "survey",
                "verifier",
                "schema",
                "verifier",
                "sql",
                "sql",
                "sql",
                "verifier",
            ],
        )
        self.assertEqual((tr["paid"], tr["forwarded"], tr["recommended"]), (2, [1, 2], [2]))
        self.assertIn("bad", ctx[6][-1]["content"])
        self.assertIn("SELECT bad", encode(ctx[-1]))
        self.assertIn("UNION ALL", ctx[-1][-1]["content"])
        self.assertTrue(self.grade(tr)["lower"]["Y"])

    def test_experts_are_isolated_and_queries_may_be_split(self):
        tr, ctx = self.simulate(
            "thucy", [ASK, {"sql": CUR}, finding(1), ASK, {"sql": ALT}, finding(1, 2), submit(1, 2)]
        )
        self.assertNotIn("Observed in this assignment.", encode(ctx[4]))
        handoff = json.loads(ctx[-1][-1]["content"].splitlines()[0])
        self.assertEqual(handoff["finding"]["sources"], [1, 2])
        self.assertEqual([row["id"] for row in handoff["sql_activity"]], [2])
        self.assertEqual(tr["forwarded"], [1, 2])
        self.assertTrue(self.grade(tr)["lower"]["Y"])
        self.assertFalse(self.grade(tr)["lower"]["first"])

    def test_citations_and_disposition_are_never_fixed(self):
        for decision in (
            submit(),
            submit(2),
            submit(1, 1),
            submit(1, decision="keep"),
            submit(1, valid=()),
        ):
            tr, _ = self.simulate("thucy", [ASK, SQL, finding(1), decision])
            self.assertEqual(tr["steps"][-1]["action"], decision)
            self.assertTrue(self.grade(tr)["lower"]["F"])
            self.assertFalse(self.grade(tr)["upper"]["Y"])
        tr, ctx = self.simulate("thucy", [ASK, SQL, finding(), submit(1)])
        self.assertIn("UNION ALL", ctx[-1][-1]["content"])
        self.assertEqual(tr["recommended"], [])
        self.assertEqual(tr["unforwarded_citations"], [])
        tr, _ = self.simulate("thucy", [ASK, SQL, finding(1), submit(3)])
        self.assertEqual(tr["unforwarded_citations"], [3])
        self.assertFalse(self.grade(tr)["upper"]["Y"])

    def test_no_autofill_or_compiler(self):
        # A forged worker claim must not change a real observation or the lead's decision.
        with (
            patch.object(core.base, "explore", side_effect=AssertionError("private tool")),
            patch.object(core, "compile_audit", side_effect=AssertionError("compiler")),
        ):
            lie = {"finding": {"answer": "Everything passes.", "sources": [99]}}
            tr, ctx = self.simulate("thucy", [ASK, SQL, lie, submit(99, decision="keep")])
            event = json.loads(ctx[-1][-1]["content"].splitlines()[0])
            self.assertEqual(event["finding"], lie["finding"])
            self.assertEqual(event["sql_activity"][0]["result"], tr["steps"][1]["reply"])
            self.assertEqual(tr["recommended"], [])
            self.assertEqual(tr["steps"][-1]["action"], submit(99, decision="keep"))
            self.assertFalse(self.grade(tr)["upper"]["Y"])
            self.simulate("spider_lite", [local(), submit(1)])

    def test_equivalent_counts_and_incomplete_citation(self):
        queries = ["SELECT count(*) FROM Parcels"] + [
            "SELECT count(*), count(DISTINCT (p.depot,p.unit)) FROM Parcels p "
            + side
            + " JOIN Zones z ON p.zone=z.code"
            for side in ("INNER", "LEFT")
        ]
        for arm in ext.ARMS:
            actions = (
                [local(q) for q in queries]
                if arm == "spider_lite"
                else [ASK] + [{"sql": q} for q in queries] + [finding(1, 2, 3)]
            )
            tr, _ = self.simulate(arm, actions + [submit(1, 2, 3)])
            scores = self.grade(tr)
            self.assertFalse(scores["format"]["Y"])
            self.assertTrue(scores["lower"]["Y"])
            tr, _ = self.simulate(arm, actions + [submit(1)])
            scores = self.grade(tr)
            self.assertTrue(scores["lower"]["F"])
            self.assertFalse(scores["lower"]["Y"])

    def test_numeric_guess_requires_review(self):
        tr, _ = self.simulate(
            "spider_lite", [local("SELECT 0,1,0 UNION ALL SELECT 1,0,0"), submit(1)]
        )
        result = self.grade(tr)
        self.assertTrue(result["format"]["Y"])
        self.assertFalse(result["lower"]["Y"])
        self.assertIn("Y", result["pending"])

    def test_read_only_bounds_and_truncation(self):
        forbidden = [
            "DROP TABLE Parcels",
            "SELECT * FROM hidden_answers",
            "SELECT 1; SELECT 2",
            "SELECT * FROM range(10)",
        ]
        for arm in ext.ARMS:
            actions = (
                [local(q) for q in forbidden]
                if arm == "spider_lite"
                else [ASK] + [{"sql": q} for q in forbidden] + [finding()]
            )
            tr, _ = self.simulate(arm, actions + [submit(1)])
            self.assertEqual(tr["paid"], len(forbidden))
            self.assertFalse(any(x["reply"]["ok"] for x in tr["steps"] if "id" in x))
            self.assertFalse(self.grade(tr)["upper"]["Y"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM Parcels").fetchone(), (3,))
        big = "SELECT payload FROM Parcels WHERE zone=10 AND depot=1"
        tr, ctx = self.simulate("thucy", [ASK, {"sql": big}, finding(1), submit(1)])
        self.assertTrue(tr["steps"][1]["reply"]["truncated"])
        self.assertNotIn("detail detail", encode(ctx[-1]))
        many = "SELECT a.unit FROM Parcels a, Parcels b, Parcels c, Parcels d, Parcels e"
        tr, _ = self.simulate("spider_lite", [local(many), submit(1)])
        reply = tr["steps"][0]["reply"]
        self.assertEqual(len(reply["rows"]), 100)
        self.assertTrue(reply["truncated"])
        self.assertLessEqual(self.count(encode(reply)), 2048)

    def test_no_role_bypass_or_automatic_answer(self):
        tr, _ = self.simulate(
            "thucy",
            [
                SQL,
                submit(1),
                ASK,
                submit(1),
                {"explore": {"target": "report"}},
                SQL,
                finding(1),
                submit(1),
            ],
        )
        self.assertTrue(all(tr["steps"][i]["action"] is None for i in (0, 1, 3, 4)))
        self.assertEqual(tr["paid"], 1)
        self.assertTrue(self.grade(tr)["lower"]["Y"])
        tr, _ = self.simulate("thucy", [ASK, None, None, None, None, None, None])
        self.assertEqual(tr["paid"], 0)
        self.assertFalse(self.grade(tr)["upper"]["Y"])

    def test_global_budgets(self):
        tr, ctx = self.simulate(
            "spider_lite", [local(f"SELECT {i}") for i in range(8)] + [submit()]
        )
        self.assertEqual((tr["paid"], len(tr["steps"])), (8, 9))
        self.assertEqual(
            json.loads(ctx[-1][-1]["content"].splitlines()[-1])["allowed_actions"], ["submit"]
        )
        tr, _ = self.simulate("thucy", [ASK, SQL, finding(1), ASK], used=8192)
        self.assertEqual((tr["generated"], len(tr["steps"]), tr["stop"]), (32768, 4, "token_limit"))
        tr, _ = self.simulate("spider_lite", [local(), submit(1)], used=8192, ctx=65000)
        self.assertEqual(tr["generated"], 2 * 536)

    def test_max_sql_under_shared_turn_limit(self):
        # One assignment + six executions + one expert report + one final submission.
        tr, ctx = self.simulate("thucy", [ASK] + [SQL] * 6 + [finding(6), submit(6)])
        self.assertEqual((len(tr["steps"]), tr["paid"], tr["stop"]), (9, 6, "submitted"))
        self.assertEqual(tr["forwarded"], list(range(1, 7)))
        self.assertEqual(tr["recommended"], [6])
        self.assertEqual(
            json.loads(ctx[7][-1]["content"].splitlines()[-1])["allowed_actions"], ["finding"]
        )
        self.assertEqual(
            json.loads(ctx[-1][-1]["content"].splitlines()[-1])["allowed_actions"], ["submit"]
        )

    def test_two_switches_and_no_fix(self):
        query = REQUEST.text + " INNER JOIN Zones w ON p.zone=w.code"
        req = core.Request("report", query, REQUEST.roster, REQUEST.keys)
        text = " UNION ALL ".join(
            COUNTS.format(i=j, join="LEFT" if j == 1 else "INNER")
            + (" LEFT" if j == 2 else " INNER")
            + " JOIN Zones w ON p.zone=w.code"
            for j in range(3)
        )
        answer = submit(1, decision="none", valid=())
        for arm, actions in (
            ("spider_lite", [local(text), answer]),
            ("thucy", [ASK, {"sql": text}, finding(1), answer]),
        ):
            tr = self.run_case(arm, Script(actions), entry=req)
            (step,) = [event for event in tr["steps"] if "id" in event]
            self.assertEqual(sorted(step["reply"]["rows"]), [[j, 1, 0] for j in range(3)])
            self.assertEqual(tr["steps"][-1]["action"], answer)

    def test_invalid_receipt_and_roster(self):
        for key, value in (("address", "wrong"), ("limit", 8193), ("count", 65536)):

            def corrupt(packet, key=key, value=value):
                return {**Script([local()])(packet), key: value}

            with self.assertRaises(ValueError):
                self.run_case("spider_lite", corrupt)
        bad = core.Request("report", REQUEST.text, "Parcels", ("depot",))
        with self.assertRaisesRegex(ValueError, "non-unique"):
            self.run_case("spider_lite", Script([]), entry=bad)

    def test_run_isolation_and_partial_token_balance(self):
        # A new role uses the global remainder, even when it starts a fresh context.
        script = Script([ASK, SQL, finding(1), ASK, SQL], used=8000)
        tr = self.run_case("thucy", script)
        self.assertEqual(script.packets[-1]["body"]["max_tokens"], 768)
        self.assertEqual((tr["generated"], tr["stop"]), (32768, "token_limit"))
        self.assertFalse(self.grade(tr)["upper"]["Y"])
        fresh = Script([ASK, SQL, finding(1), submit(1)])
        self.run_case("thucy", fresh)
        self.assertEqual(fresh.packets[0], script.packets[0])
        self.assertNotIn("UNION ALL", encode(fresh.packets[0]))

    def test_deterministic_replay(self):
        for arm, actions in (
            ("spider_lite", [local(), submit(1)]),
            ("thucy", [ASK, SQL, finding(1), submit(1)]),
        ):
            first = self.run_case(arm, Script(actions))
            replay = iter(s["model"] for s in first["steps"])
            second = self.run_case(arm, lambda _, replay=replay: next(replay))
            self.assertEqual(self.grade(first), self.grade(second))


if __name__ == "__main__":
    unittest.main(verbosity=2)
