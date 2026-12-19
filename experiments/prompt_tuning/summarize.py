import json
import statistics as st
import sys
from collections import defaultdict

rows = [json.loads(l) for l in open(sys.argv[1])]
errs = [r for r in rows if "error" in r]
print(len(rows), "runs,", len(errs), "errors")
for e in errs[:2]:
    print("ERROR", e["error"][-600:])
group = defaultdict(list)
keys = sys.argv[2].split(",")
for r in rows:
    if "error" not in r:
        group[tuple(len(r[k]) if isinstance(r[k], list) else r[k] for k in keys)].append(r)


def m(xs):
    return f"{st.mean(xs):.3f}"


print(
    f"{'group':28} n  hold cur→tuned   all(no rep) cur→tuned  all(rep) cur→tuned  calls cur→tuned  accept  worse-on-all  lines"
)
for k, rs in sorted(group.items()):
    worse = sum(1 for r in rs if r["tuned_all_no_repair"] < r["current_all_no_repair"])
    print(
        f"{str(k):28} {len(rs)}  {m([r['current_holdout'] for r in rs])}→{m([r['tuned_holdout'] for r in rs])}   "
        f"{m([r['current_all_no_repair'] for r in rs])}→{m([r['tuned_all_no_repair'] for r in rs])}     "
        f"{m([r['current_all_with_repair'] for r in rs])}→{m([r['tuned_all_with_repair'] for r in rs])}   "
        f"{st.mean([r['calls_current'] for r in rs]):.0f}→{st.mean([r['calls_tuned'] for r in rs]):.1f}      "
        f"{sum(r['accept'] for r in rs)}/{len(rs)}    {worse}/{len(rs)}       {st.mean([r['lines'] for r in rs]):.0f}"
    )
