"""Evidence pack, evidence-constrained STR draft and deterministic claim checker.

Every claim in a draft carries (a) the evidence IDs it relies on and (b) the
concrete values it asserts. The checker re-derives those values from the
ledger and rejects anything it cannot prove.
"""
from __future__ import annotations
import pandas as pd


def fmt_inr(x):
    return f"Rs {x:,.2f}"


def evidence_pack(sub, acc, tags, cf, score, exits=None):
    own_in = sub[sub.dst == acc].sort_values("amount", ascending=False)
    own_out = sub[sub.src == acc].sort_values("amount", ascending=False)
    return dict(account=acc, risk=round(score, 3), typologies=tags, counterfactual=cf,
                inflows=own_in.txn_id.tolist(), outflows=own_out.txn_id.tolist(),
                exits=list(exits or []))


def draft_str(pack, ledger: pd.DataFrame):
    """Template drafter (stand-in for the on-site LLM, which must emit the same schema)."""
    L = ledger.set_index("txn_id"); acc = pack["account"]; claims = []
    if pack["inflows"]:
        ids = pack["inflows"]
        claims.append(dict(text=f"Account {acc} received {len(ids)} credits totalling {fmt_inr(L.loc[ids].amount.sum())} "
                                f"from {L.loc[ids].src.nunique()} distinct remitters.",
                           evidence=ids, asserts=dict(kind="aggregate_in", account=acc, count=len(ids),
                                                     total=round(L.loc[ids].amount.sum(), 2))))
    if pack["outflows"]:
        ids = pack["outflows"]
        claims.append(dict(text=f"It sent {len(ids)} debits totalling {fmt_inr(L.loc[ids].amount.sum())}.",
                           evidence=ids, asserts=dict(kind="aggregate_out", account=acc, count=len(ids),
                                                     total=round(L.loc[ids].amount.sum(), 2))))
    for tid in pack["inflows"][:2] + pack["outflows"][:2]:
        r = L.loc[tid]
        claims.append(dict(text=f"On {r.ts:%d %b %Y %H:%M}, {fmt_inr(r.amount)} moved from {r.src} to {r.dst} via {r.channel} ({tid}).",
                           evidence=[tid], asserts=dict(kind="txn", txn_id=tid, src=r.src, dst=r.dst,
                                                        amount=float(r.amount), ts=str(r.ts), channel=r.channel)))
    for tid in pack["exits"][:2]:
        r = L.loc[tid]
        claims.append(dict(text=f"Funds left India: {fmt_inr(r.amount)} from {r.src} to overseas beneficiary {r.dst} on {r.ts:%d %b %Y %H:%M} ({tid}).",
                           evidence=[tid], asserts=dict(kind="txn", txn_id=tid, src=r.src, dst=r.dst,
                                                        amount=float(r.amount), ts=str(r.ts), channel=r.channel, cross_border=1)))
    cf = pack["counterfactual"]
    if cf["removed"]:
        claims.append(dict(text=f"Model risk {cf['base']:.2f}; excluding {len(cf['removed'])} transfer{'s' if len(cf['removed']) != 1 else ''} lowers it to {cf['after']:.2f}.",
                           evidence=cf["removed"], asserts=dict(kind="counterfactual", base=cf["base"], after=cf["after"])))
    if pack["typologies"]:
        claims.append(dict(text="Observed pattern(s): " + ", ".join(pack["typologies"]).replace("_", " ") + ".",
                           evidence=pack["inflows"] + pack["outflows"] + pack["exits"],
                           asserts=dict(kind="typology", tags=pack["typologies"])))
    return claims


def check_claim(c, ledger_idx, pack):
    ev = c.get("evidence") or []
    if not ev:
        return False, "no evidence cited"
    missing = [e for e in ev if e not in ledger_idx.index]
    if missing:
        return False, f"unknown evidence id {missing[0]}"
    a, rows = c["asserts"], ledger_idx.loc[ev]
    k = a.get("kind")
    if k in ("aggregate_in", "aggregate_out"):
        col = "dst" if k == "aggregate_in" else "src"
        if not (rows[col] == a["account"]).all():
            return False, "evidence does not involve the account"
        if a["count"] != len(ev):
            return False, "count mismatch"
        if abs(rows.amount.sum() - a["total"]) > 1:
            return False, "total mismatch"
    elif k == "txn":
        r = rows.iloc[0]
        for f in ("src", "dst", "channel"):
            if r[f] != a[f]:
                return False, f"{f} mismatch"
        if abs(r.amount - a["amount"]) > 1:
            return False, "amount mismatch"
        if str(r.ts) != a["ts"]:
            return False, "timestamp mismatch"
        if a.get("cross_border") and r.cross_border != 1:
            return False, "not a cross-border transfer"
    elif k == "counterfactual":
        cf = pack["counterfactual"]
        if set(ev) != set(cf["removed"]) or abs(a["base"] - cf["base"]) > 1e-3 or abs(a["after"] - cf["after"]) > 1e-3:
            return False, "counterfactual mismatch"
    elif k == "typology":
        if not set(a["tags"]) <= set(pack["typologies"]):
            return False, "pattern not detected"
    else:
        return False, "unknown claim type"
    return True, "verified"
