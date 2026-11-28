"""Real-data validation on the Elliptic Bitcoin dataset (Weber et al., 2019).

Standard temporal split: train on time steps 1-34, test on 35-49, illicit class
F1 as the headline metric (as in the original paper). Unknown-label nodes are
used only as graph context, never for training or scoring.
"""
import json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.metrics import f1_score, precision_score, recall_score, average_precision_score

D = Path(sys.argv[1] if len(sys.argv) > 1 else "/home/user/data/elliptic")
t0 = time.time()
X = pd.read_csv(D / "elliptic_txs_features.csv", header=None)
X.columns = ["txId", "ts"] + [f"f{i}" for i in range(X.shape[1] - 2)]
y = pd.read_csv(D / "elliptic_txs_classes.csv").set_index("txId")["class"].reindex(X.txId).values
E = pd.read_csv(D / "elliptic_txs_edgelist.csv")
X = X.set_index("txId")
LOCAL = [f"f{i}" for i in range(93)]          # local features (first 94 incl. timestep)
ALL = [f"f{i}" for i in range(X.shape[1] - 1)]

# one round of neighbour aggregation over local features (in- and out-neighbours separately)
def agg(src, dst, name):
    m = pd.DataFrame({"n": src}).join(X[LOCAL], on="n").groupby(dst)[LOCAL].mean()
    m.columns = [f"{name}_{c}" for c in m.columns]
    return m
NIN = agg(E.txId1.values, E.txId2.values, "in")      # features of senders into a tx
NOUT = agg(E.txId2.values, E.txId1.values, "out")    # features of txs it pays into
deg = pd.DataFrame({"in_deg": E.groupby("txId2").size(), "out_deg": E.groupby("txId1").size()})
G = X.join(NIN).join(NOUT).join(deg).fillna(0)
NB = list(NIN.columns) + list(NOUT.columns) + ["in_deg", "out_deg"]

lab = y != "unknown"; yb = (y == "1").astype(int)
tr = lab & (X.ts.values <= 34); te = lab & (X.ts.values >= 35)

def run(name, model, cols):
    model.fit(G.loc[tr, cols], yb[tr]); p = model.predict_proba(G.loc[te, cols])[:, 1]; pr = (p >= 0.5).astype(int)
    return dict(model=name, n_features=len(cols), illicit_f1=round(f1_score(yb[te], pr), 3),
                precision=round(precision_score(yb[te], pr), 3), recall=round(recall_score(yb[te], pr), 3),
                pr_auc=round(average_precision_score(yb[te], p), 3))

res = [run("RandomForest, local features", RandomForestClassifier(n_estimators=50, max_features=50, n_jobs=-1, random_state=0), LOCAL),
       run("RandomForest, all features", RandomForestClassifier(n_estimators=50, max_features=50, n_jobs=-1, random_state=0), ALL),
       run("GBM, local features", HistGradientBoostingClassifier(max_iter=300, random_state=0), LOCAL),
       run("GBM, local + neighbour aggregation (ours)", HistGradientBoostingClassifier(max_iter=300, random_state=0), LOCAL + NB),
       run("GBM, all + neighbour aggregation (ours)", HistGradientBoostingClassifier(max_iter=300, random_state=0), ALL + NB)]
out = dict(dataset="Elliptic (real Bitcoin transactions)", nodes=len(X), edges=len(E),
           labelled_train=int(tr.sum()), labelled_test=int(te.sum()), illicit_test=int(yb[te].sum()),
           split="temporal: train ts 1-34, test ts 35-49", results=res, runtime_s=round(time.time() - t0))
Path("results").mkdir(exist_ok=True); Path("results/real_elliptic.json").write_text(json.dumps(out, indent=2))
print(json.dumps(out, indent=2))
