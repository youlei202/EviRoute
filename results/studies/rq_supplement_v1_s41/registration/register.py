"""Generate the six-plan schedule without reading timings or answers."""
import csv
import io
import random
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent.parent
plans = ['replay', 'preagg', 'row', 'shared_cte', 'shared_outer', 'group']
positions = ['first', 'second', 'third', 'fourth', 'fifth', 'sixth']
with (BASE/'phase5_design/inputs.csv').open() as f:
    inputs = list(csv.DictReader(f))
assert len(inputs) == len({r['state'] for r in inputs}) == 23
buf = io.StringIO()
writer = csv.writer(buf, lineterminator='\n')
writer.writerow(['block','process_seed','panel','state','phase','round', *positions])
counts = Counter()
for seed in (11, 23, 47):
    rng = random.Random(seed)
    for r in inputs:
        for i in range(17):
            order = plans.copy()
            rng.shuffle(order)
            phase = 'warmup' if i < 2 else 'measured'
            writer.writerow([f"rqs41-{seed}-{r['state']}-{i:02d}",seed,r['panel'],r['state'],
                             phase,i+1 if i<2 else i-1,*order])
            counts[r['panel'],phase] += len(order)
assert counts == {('main','warmup'):324,('main','measured'):2430,
                  ('sensitivity','warmup'):504,('sensitivity','measured'):3780}
target = HERE/'timing.csv'
if not __debug__ or sys.argv[1:] not in ([], ['--create']):
    raise SystemExit('Use python3 register.py [--create] with assertions enabled')
if sys.argv[1:]:
    with target.open('xb') as f:
        f.write(buf.getvalue().encode())
assert target.read_bytes() == buf.getvalue().encode()
print("Six-plan schedule verified", counts)
