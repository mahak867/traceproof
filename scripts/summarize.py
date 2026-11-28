import json, glob, statistics as st
from collections import defaultdict
R = defaultdict(list)
for f in sorted(glob.glob("results/metrics_*.json")):
    R[json.load(open(f))["mode"]].append(json.load(open(f)))
rows = []
for mode, rs in R.items():
    for m in ["rules_baseline", "gbm_own_features", "gbm_graph_features"]:
        for k in ["pr_auc", "precision_at_k", "recall_at_k"]:
            v = [r["detection"][m][k] for r in rs]
            rows.append((mode, m, k, f"{st.mean(v):.3f} ± {st.pstdev(v):.3f}"))
    for k in ["typology_tag_accuracy_on_tp", "counterfactual_flips_below_0.5", "median_seconds_per_case_cpu", "true_positive_alerts", "alerts_investigated"]:
        v = [r["investigation"][k] for r in rs]
        rows.append((mode, "investigation", k, f"{st.mean(v):.3f}"))
    for k in ["clean_claims", "false_rejections", "overall_catch_rate"]:
        v = [r["claim_checker"][k] for r in rs]
        rows.append((mode, "checker", k, f"{st.mean(v):.3f}"))
for r in rows: print(" | ".join(map(str, r)))
json.dump(rows, open("results/summary.json", "w"), indent=1)
