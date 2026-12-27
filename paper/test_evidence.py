"""Small checks for observable agreement, reference-side diagnostics and reuse."""
import unittest

from evidence import decode, load, screen, shared_error, substitution
from containment import contains


class EvidenceTests(unittest.TestCase):
    def test_equal_empty_bags_require_equal_width(self):
        self.assertTrue(screen({"pool": [[1, 2, 0], [1, 2, 0]]})["empty"])
        self.assertFalse(screen({"pool": [[1, 2, 0], [1, 3, 0]]})["agree"])
        self.assertTrue(screen({"pool": [[1, 1, 1], [1, 1, 1]]})["nonempty"])

    def test_failed_execution_and_single_draft_do_not_agree(self):
        for pool in ([], [[1, 1, 1]], [[None, 0, 0], [None, 0, 0]]):
            self.assertFalse(screen({"pool": pool})["agree"])

    def test_reference_is_used_only_for_diagnosis(self):
        r = dict(pool=[[1, 1, 0], [1, 1, 0]], reference=2, reference_rows=8, recoverable=False)
        self.assertTrue(shared_error(r))
        for change in (dict(recoverable=True), dict(reference=None), dict(reference_rows=0),
                       dict(pool=r["pool"] + [[2, 1, 8]])):
            self.assertTrue(screen(r | change)["agree"])
            self.assertFalse(shared_error(r | change))

    def test_projection_preserves_rows_multiplicity_types_and_column_order(self):
        rows = [(1, 9, "a"), (2, 8, "b"), (2, 8, "b")]
        self.assertTrue(contains(rows, [(2, "b"), (1, "a"), (2, "b")]))
        self.assertFalse(contains(rows, [(2, "a"), (1, "b"), (2, "b")]))
        self.assertFalse(contains(rows, [(1, "a"), (2, "b")]))
        self.assertFalse(contains([(1, "a")], [(1.0, "a")]))
        self.assertFalse(contains([(1, "a")], [("a", 1)]))

    def test_identical_inputs_cannot_receive_different_frozen_labels(self):
        view = dict(answers={k: [b, 3, 150] for k, b in zip("QBC", [1, 2, 2])},
                    prompts={"Q": 0, "B": 0, "C": 1}, early=0)
        with self.assertRaises(AssertionError):
            decode(dict(main=view, reference=1), "main")

    def test_substitution_bound_is_path_specific(self):
        _, main, pairs = load("spider", "Gemma31B")
        totals = substitution(pairs, False)
        self.assertEqual((len(pairs), totals["changed_set"], totals["max_recoverable"]), (924, 14, 0))
        self.assertEqual((totals["order_gain"], totals["order_loss"]), (10, 5))
        self.assertEqual(substitution(main, True)["max_recoverable"], 4)

    def test_endpoints_can_mask_both_directions(self):
        _, _, pairs = load("spider", "32B")
        trajectories = {r["id"]: tuple(r["hits"][a]["hit"] for a in "QBC")
                        for r in pairs if r["id"] in (1436, 1437)}
        self.assertEqual(trajectories, {1436: (1, 0, 1), 1437: (0, 1, 0)})


if __name__ == "__main__":
    unittest.main()
