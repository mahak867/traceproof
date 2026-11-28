"""Real-benchmark validation on IBM AMLworld HI-Small (Altman et al., NeurIPS 2023).

Task: classify each transaction as laundering or not (edge classification).
Temporal split 60/20/20 by transaction time, as in Altman et al. / Egressy et al.
Threshold chosen on validation for best minority-class F1, then reported on test.
Account features are computed from transaction structure only (no labels).
"""
import json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import f1_score, precision_score, recall_score, average_precision_score

P = Path(sys.argv[1] if len(sys.argv) > 1 else "/home/user/data/amlworld/HI-Small_Trans.csv")
t0 = time.time()
df = pd.read_csv(P)
df.columns = ["ts", "from_bank", "src", "to_bank", "dst", "amt_recv", "cur_recv", "amt_paid", "cur_paid", "fmt", "y"]
df["ts"] = pd.to_datetime(df.ts, format="%Y/%m/%d %H:%M")
df["src"] = df.from_bank.astype(str) + "_" + df.src; df["dst"] = df.to_bank.astype(str) + "_" + df.dst
df = df.sort_values("ts").reset_index(drop=True)
for c in ["cur_recv", "cur_paid", "fmt"]:
    df[c] = df[c].astype("category").cat.codes
df["log_amt"] = np.log1p(df.amt_paid); df["log_recv"] = np.log1p(df.amt_recv)
df["same_bank"] = (df.from_bank == df.to_bank).astype(int); df["self_loop"] = (df.src == df.dst).astype(int)
df["fx"] = (df.cur_recv != df.cur_paid).astype(int); df["hour"] = df.ts.dt.hour; df["dow"] = df.ts.dt.dayofweek
EDGE = ["log_amt", "log_recv", "cur_recv", "cur_paid", "fmt", "same_bank", "self_loop", "fx", "hour", "dow"]

# ---- account features (structure only, no labels) ----
o, i = df.groupby("src"), df.groupby("dst")
A = pd.DataFrame({"out_deg": o.size(), "in_deg": i.size(), "uniq_out": o.dst.nunique(), "uniq_in": i.src.nunique(),
                  "out_amt": np.log1p(o.amt_paid.sum()), "in_amt": np.log1p(i.amt_recv.sum()),
                  "n_fmt_out": o.fmt.nunique(), "n_cur_out": o.cur_paid.nunique(),
                  "mean_out": o.log_amt.mean(), "std_out": o.log_amt.std()}).fillna(0)
A["pass_ratio"] = np.minimum(A.in_amt, A.out_amt) / (np.maximum(A.in_amt, A.out_amt) + 1e-9)
OWN = list(A.columns)
# one-hop neighbour mean of account features (message passing)
und = pd.concat([df[["src", "dst"]], df[["dst", "src"]].rename(columns={"dst": "src", "src": "dst"})]).drop_duplicates()
NBF = und.join(A, on="dst").groupby("src")[OWN].mean(); NBF.columns = ["nb_" + c for c in OWN]
A = A.join(NBF).fillna(0); ACC = list(A.columns)
def attach(cols, prefix, key):
    X = A[cols].reindex(df[key]).to_numpy(); return pd.DataFrame(X, columns=[f"{prefix}_{c}" for c in cols])
S_own, D_own = attach(OWN, "s", "src"), attach(OWN, "d", "dst")
S_nb, D_nb = attach([c for c in ACC if c.startswith("nb_")], "s", "src"), attach([c for c in ACC if c.startswith("nb_")], "d", "dst")
F = pd.concat([df[EDGE], S_own, D_own, S_nb, D_nb], axis=1)

n = len(df); a, b = int(.6 * n), int(.8 * n)
tr, va, te = slice(0, a), slice(a, b), slice(b, n)
y = df.y.values

def run(name, cols):
    m = HistGradientBoostingClassifier(max_iter=400, learning_rate=0.08, max_leaf_nodes=63, random_state=0)
    m.fit(F.iloc[tr][cols], y[tr])
    pv = m.predict_proba(F.iloc[va][cols])[:, 1]
    ths = np.quantile(pv, np.linspace(0.98, 0.99995, 200))
    th = max(ths, key=lambda t: f1_score(y[va], pv >= t))
    pt = m.predict_proba(F.iloc[te][cols])[:, 1]; pr = pt >= th
    return dict(model=name, n_features=len(cols), minority_f1=round(f1_score(y[te], pr) * 100, 2),
                precision=round(precision_score(y[te], pr) * 100, 2), recall=round(recall_score(y[te], pr) * 100, 2),
                pr_auc=round(average_precision_score(y[te], pt), 4))

res = [run("GBM, transaction features only", EDGE),
       run("GBM, + account features", EDGE + list(S_own.columns) + list(D_own.columns)),
       run("GBM, + account + neighbour aggregation (ours)", list(F.columns))]
out = dict(dataset="IBM AMLworld HI-Small", transactions=n, laundering=int(y.sum()),
           laundering_rate=round(float(y.mean()) * 100, 3), accounts=len(A), split="temporal 60/20/20",
           test_laundering=int(y[te].sum()), results=res, runtime_s=round(time.time() - t0))
Path("results/real_amlworld.json").write_text(json.dumps(out, indent=2)); print(json.dumps(out, indent=2))
