"""Small example of the paper's actual intermediate control. Requires SQLGlot."""
import importlib.util
import json
from pathlib import Path
import sys


def load_planner():
    # The execution engine already has a module named prepare. Give the
    # E14 planner a distinct import name, as in the original audit script.
    root = Path(__file__).resolve().parents[1] / "studies/repair_e14"
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location("planning", root / "prepare.py")
    planner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(planner)
    return planner


def main():
    planner = load_planner()
    plan_c = [("orders", ["quantity", "order_id"]), ("products", ["sku"])]
    # The question-based ranking includes one field absent from C.
    order_q = [("products", ["sku"]), ("orders", ["order_id", "price", "quantity"])]
    rows_c = [("p", 0, "[2, 41]"), ("p", 0, "[null, 42]"), ("p", 1, '["M8"]')]
    plan_b, rows_b = planner.reorder(plan_c, rows_c, order_q)
    assert planner.fields(plan_b) == planner.fields(plan_c)
    assert plan_b == [("products", ["sku"]), ("orders", ["order_id", "quantity"])]
    assert [(i, json.loads(data)) for _, i, data in rows_b] == [
        (1, [41, 2]), (1, [42, None]), (0, ["M8"])
    ]
    for arm, plan, rows in [("C", plan_c, rows_c), ("B", plan_b, rows_b)]:
        print(arm)
        for index, (table, fields) in enumerate(plan):
            print(" ", table, fields, [json.loads(data) for _, i, data in rows if i == index])


if __name__ == "__main__":
    main()
