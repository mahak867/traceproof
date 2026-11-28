"""Local investigation subgraph, typology tagging and counterfactual explanation."""
from datetime import timedelta

import networkx as nx
import pandas as pd

from .features import account_features


def local_tx(tx, acc):
    nbrs = set(tx.loc[tx.src == acc, "dst"]) | set(tx.loc[tx.dst == acc, "src"]) | {acc}
    return tx[tx.src.isin(nbrs) | tx.dst.isin(nbrs)]


def score_account(model, cols, tx_local, acc):
    F = account_features(tx_local, [acc] + sorted(set(tx_local.src) | set(tx_local.dst) - {acc}))
    return float(model.predict_proba(F.loc[[acc], cols])[0, 1])


def counterfactual(model, cols, tx, acc, max_remove=5):
    """Greedily remove the account's largest transfers until risk falls below 0.5."""
    loc = local_tx(tx, acc)
    base = score_account(model, cols, loc, acc)
    own = loc[(loc.src == acc) | (loc.dst == acc)].sort_values("amount", ascending=False)
    removed, cur = [], base
    for tid in own.txn_id[:max_remove]:
        removed.append(tid)
        cur = score_account(model, cols, loc[~loc.txn_id.isin(removed)], acc)
        if cur < 0.5:
            break
    return dict(base=round(base, 3), after=round(cur, 3), removed=removed)


def flow_subgraph(tx, acc, hours=72, hops=3):
    """Money-flow neighbourhood around the account inside a time window."""
    own = tx[(tx.src == acc) | (tx.dst == acc)]
    # centre the window on the account's high-value activity, not its whole history
    t0 = own[own.amount >= own.amount.quantile(0.75)].ts if len(own) else own.ts
    if t0.empty:
        return tx.iloc[0:0]
    lo, hi = t0.min() - timedelta(hours=hours), t0.max() + timedelta(hours=hours)
    w = tx[(tx.ts >= lo) & (tx.ts <= hi)]
    keep, frontier = {acc}, {acc}
    for _ in range(hops):
        e = w[w.src.isin(frontier) | w.dst.isin(frontier)]
        # follow only accounts with few counterparties (avoid exploding through merchants)
        nxt = (set(e.src) | set(e.dst)) - keep
        deg = pd.concat([w.src, w.dst]).value_counts()
        frontier = {a for a in nxt if deg.get(a, 0) <= 25}
        keep |= frontier
    return w[w.src.isin(keep) & w.dst.isin(keep)]


def tag_typologies(sub, acc):
    tags = []
    ins, outs = sub[sub.dst == acc], sub[sub.src == acc]
    if ins.src.nunique() >= 5:
        tags.append("fan_in")
    if outs.dst.nunique() >= 5:
        tags.append("fan_out")
    if len(ins) and len(outs):
        hold = (outs.ts.min() - ins.ts.min()).total_seconds() / 60
        if 0 <= hold <= 180 and outs.amount.sum() >= 0.8 * ins.amount.sum():
            tags.append("rapid_pass_through")
    G = nx.DiGraph(); G.add_edges_from(zip(sub.src, sub.dst))
    try:
        if any(acc in c for c in nx.simple_cycles(G, length_bound=8)):
            tags.append("cycle")
    except TypeError:  # older networkx
        if any(acc in c for c in nx.simple_cycles(G)):
            tags.append("cycle")
    if forward_exits(sub, acc):
        tags.append("cross_border_exit")
    return tags


def forward_exits(sub, acc, max_hours=96):
    """Cross-border transfers reachable from `acc` by following money forward in time
    (each hop must happen after the previous one, within max_hours)."""
    s = sub.sort_values("ts")
    big_in = s[s.dst == acc]
    start = big_in.ts.min() if len(big_in) else s.ts.min()
    reach = {acc: start}
    for r in s.itertuples():
        t0 = reach.get(r.src)
        if t0 is not None and t0 <= r.ts <= t0 + timedelta(hours=max_hours):
            if r.dst not in reach:
                reach[r.dst] = r.ts
    return s[(s.cross_border == 1) & s.src.isin(reach) & s.apply(
        lambda r: reach.get(r.src) is not None and r.ts >= reach[r.src], axis=1)].txn_id.tolist()
