"""Account-level graph features: own behaviour + 1-hop neighbour aggregation
(a lightweight stand-in for GNN message passing)."""
import numpy as np
import pandas as pd

OWN = ["in_deg", "out_deg", "in_amt", "out_amt", "pass_ratio", "uniq_in", "uniq_out",
       "xb_out_share", "med_hold_min", "burst"]


def account_features(tx: pd.DataFrame, accounts) -> pd.DataFrame:
    f = pd.DataFrame(index=pd.Index(accounts, name="account"))
    g_in, g_out = tx.groupby("dst"), tx.groupby("src")
    f["in_deg"] = g_in.size(); f["out_deg"] = g_out.size()
    f["in_amt"] = g_in.amount.sum(); f["out_amt"] = g_out.amount.sum()
    f["uniq_in"] = g_in.src.nunique(); f["uniq_out"] = g_out.dst.nunique()
    f["xb_out_share"] = g_out.cross_border.mean()
    f = f.fillna(0)
    f["pass_ratio"] = np.minimum(f.in_amt, f.out_amt) / (np.maximum(f.in_amt, f.out_amt) + 1)
    # median minutes between receiving money and next outgoing transfer
    first_in = tx.groupby("dst").ts.min(); first_out = tx.groupby("src").ts.min()
    hold = (first_out.reindex(f.index) - first_in.reindex(f.index)).dt.total_seconds() / 60
    f["med_hold_min"] = hold.where(hold >= 0).fillna(1e5)
    # burstiness: share of activity in the busiest 24h window
    allt = pd.concat([tx[["src", "ts"]].rename(columns={"src": "a"}), tx[["dst", "ts"]].rename(columns={"dst": "a"})])
    allt["day"] = allt.ts.dt.floor("D")
    per = allt.groupby(["a", "day"]).size()
    f["burst"] = (per.groupby(level=0).max() / per.groupby(level=0).sum()).reindex(f.index).fillna(0)
    for c in ["in_amt", "out_amt"]:
        f[c] = np.log1p(f[c])
    # neighbour aggregation (mean of counterparties' own features)
    edges = pd.concat([tx[["src", "dst"]], tx[["dst", "src"]].rename(columns={"dst": "src", "src": "dst"})])
    edges = edges[edges.dst.isin(f.index)]
    nb = edges.merge(f[OWN], left_on="dst", right_index=True).groupby("src")[OWN].mean()
    nb.columns = ["nb_" + c for c in nb.columns]
    return f.join(nb).fillna(0)
