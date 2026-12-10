"""TraceProof demo backend.

Run:  python -m uvicorn api.main:app --port 8000   then open http://localhost:8000

Wraps the existing pipeline (synth -> features -> GBM detector -> explain ->
evidence-constrained STR -> claim checker) on Gen(seed=1, hard=True) and adds the
governance layer: analyst approval, kill switch and a hash-chained audit log.
All data is synthetic.
"""
from __future__ import annotations

import copy
import os
import pickle
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sklearn.model_selection import train_test_split
from threadpoolctl import threadpool_limits

from traceproof import detect, explain, report
from traceproof.audit import AuditLog, verify as verify_chain
from traceproof.features import OWN, account_features
from traceproof.synth import Gen

threadpool_limits(int(os.environ.get("TRACEPROOF_THREADS", "2")))  # shared CPU: avoid OpenMP oversubscription
SEED, HARD = 1, True
MODEL_VERSION = f"gbm-graph-features/seed{SEED}/{'hard' if HARD else 'easy'}"
DRAFTER_VERSION = "template-drafter-v1"


# ----------------------------------------------------------------- pipeline
class World:
    """Ledger, trained detector and top-K alerts. Built once, on first use."""

    def __init__(self):
        t = time.time()
        self.tx, labels, self.cases_truth = Gen(seed=SEED, hard=HARD).build()
        F = account_features(self.tx, labels.account)
        y = labels.set_index("account").loc[F.index, "mule"]
        self.cols = OWN + [c for c in F.columns if c.startswith("nb_")]
        tr, te = train_test_split(F.index, test_size=0.4, stratify=y, random_state=SEED)
        self.k = int(0.02 * len(te))
        self.model = detect.train(F.loc[tr], y[tr], self.cols, SEED)
        s = self.model.predict_proba(F.loc[te, self.cols])[:, 1]
        order = np.argsort(-s)[: self.k]
        self.alerts = [(te[i], float(s[i])) for i in order]
        self.score = dict(self.alerts)
        self.L = self.tx.set_index("txn_id")
        self.build_s = round(time.time() - t, 1)


_world: World | None = None
_wlock = threading.Lock()


CACHE = Path(os.environ.get("TRACEPROOF_CACHE", str(ROOT / "data" / f"world_seed{SEED}_{'hard' if HARD else 'easy'}.pkl")))


def world() -> World:
    """Build (or load the cached) ledger + model. The cache makes demo start-up instant;
    it is a pure function of the seed, so deleting it just rebuilds the same world."""
    global _world
    with _wlock:
        if _world is None:
            if CACHE.exists():
                with CACHE.open("rb") as f:
                    _world = pickle.load(f)
            else:
                _world = World()
                CACHE.parent.mkdir(parents=True, exist_ok=True)
                with CACHE.open("wb") as f:
                    pickle.dump(_world, f)
        return _world


_audit_path = os.environ.get("TRACEPROOF_AUDIT_PATH", str(ROOT / "data" / "audit.jsonl"))
if _audit_path:
    Path(_audit_path).parent.mkdir(parents=True, exist_ok=True)
AUDIT = AuditLog(_audit_path or None)


def _last_kill_switch(entries) -> bool:
    """Kill-switch state is recovered from the audit log, so a restart cannot silently re-enable the AI."""
    for e in reversed(entries):
        if e["event"] == "kill_switch":
            return bool(e["data"].get("enabled"))
    return False


STATE = dict(kill_switch=_last_kill_switch(AUDIT.entries))
CASES: dict[str, dict] = {}
_clock = threading.Lock()


def _check(claims, pack):
    W = world()
    for c in claims:
        ok, why = report.check_claim(c, W.L, pack)
        c["verified"], c["verdict"] = bool(ok), why
    return claims


def _public_claim(i, c):
    return dict(idx=i, text=c["text"], kind=c["asserts"].get("kind"), evidence=c["evidence"],
                verified=c["verified"], verdict=c["verdict"], edited=c.get("edited", False))


def get_case(acc: str, actor="system") -> dict:
    W = world()
    if acc not in W.score:
        raise HTTPException(404, f"{acc} is not in the alert queue")
    with _clock:
        if acc in CASES:
            return CASES[acc]
        t0 = time.time()
        sub = explain.flow_subgraph(W.tx, acc)
        tags = explain.tag_typologies(sub, acc)
        cf = explain.counterfactual(W.model, W.cols, W.tx, acc)
        exits = explain.forward_exits(sub, acc)
        pack = report.evidence_pack(sub, acc, tags, cf, cf["base"], exits)
        case = dict(account=acc, sub=sub, pack=pack, claims=None, removed=[], status="open",
                    opened_at=time.time(), seconds_to_explain=round(time.time() - t0, 3))
        # A decision already in the audit log survives a restart: a case cannot be decided twice.
        for e in AUDIT.for_case(acc):
            if e["event"] in ("analyst_approved", "analyst_rejected"):
                case["status"] = "approved" if e["event"] == "analyst_approved" else "rejected"
        CASES[acc] = case
        AUDIT.append("alert_opened", actor=actor, case=acc, risk=pack["risk"], typologies=tags,
                     model=MODEL_VERSION, counterfactual=cf)
        return case


def ensure_draft(case: dict) -> list:
    if STATE["kill_switch"]:
        raise HTTPException(423, "AI drafting is disabled by the kill switch")
    if case["claims"] is None:
        W = world()
        claims = _check(report.draft_str(case["pack"], W.tx), case["pack"])
        case["claims"] = claims
        case["original_claims"] = copy.deepcopy(claims)
        AUDIT.append("str_drafted", case=case["account"], drafter=DRAFTER_VERSION, claims=len(claims),
                     evidence_ids=sorted({e for c in claims for e in c["evidence"]}))
        AUDIT.append("claim_checked", case=case["account"],
                     verdicts=[dict(idx=i, verified=c["verified"], verdict=c["verdict"]) for i, c in enumerate(claims)])
    return case["claims"]


# ------------------------------------------------------------ text -> asserts
AMT = r"Rs\s*([\d,]+(?:\.\d+)?)"


def _amt(s):
    return round(float(s.replace(",", "")), 2)


def parse_claim_text(text: str, old: dict) -> tuple[dict, list]:
    """Re-derive the structured assertions from an analyst-edited sentence, so the
    deterministic checker judges what the sentence now *says*."""
    a, ev = copy.deepcopy(old["asserts"]), list(old["evidence"])
    k = a.get("kind")
    if k in ("aggregate_in", "aggregate_out"):
        word = "received" if k == "aggregate_in" else "sent"
        m = re.search(rf"{word}\s+(\d+)\s+\w+\s+totalling\s+{AMT}", text)
        if m:
            a["count"], a["total"] = int(m.group(1)), _amt(m.group(2))
        m = re.search(r"Account\s+(\w+)", text)
        if m and k == "aggregate_in":
            a["account"] = m.group(1)
    elif k == "txn":
        m = re.search(AMT, text)
        if m:
            a["amount"] = _amt(m.group(1))
        m = re.search(r"from\s+(\w+)\s+to\s+(?:overseas beneficiary\s+)?(\w+)", text)
        if m:
            a["src"], a["dst"] = m.group(1), m.group(2)
        m = re.search(r"via\s+(\w+)", text)
        if m:
            a["channel"] = m.group(1)
        m = re.search(r"(\d{1,2} \w{3} \d{4} \d{2}:\d{2})", text)
        if m:
            try:
                new = datetime.strptime(m.group(1), "%d %b %Y %H:%M")
                oldts = datetime.fromisoformat(old["asserts"]["ts"])
                if new != oldts.replace(second=0, microsecond=0):
                    a["ts"] = str(new)
            except ValueError:
                a["ts"] = m.group(1)
        m = re.search(r"\((TXN\w*)\)", text)
        if m:
            ev = [m.group(1)]
            a["txn_id"] = m.group(1)
    elif k == "counterfactual":
        m = re.search(r"risk\s+([\d.]+);\s*excluding\s+(\d+)\s+transfers? lowers it to\s+([\d.]+)", text)
        if m:
            a["base"], a["after"] = float(m.group(1)), float(m.group(3))
            n = int(m.group(2))
            if n != len(ev):
                ev = ev[:n] if n < len(ev) else ev + ["TXN_UNSPECIFIED"] * (n - len(ev))
    elif k == "typology":
        m = re.search(r":\s*(.+?)\.?\s*$", text)
        if m:
            a["tags"] = [t.strip().replace(" ", "_") for t in m.group(1).split(",") if t.strip()]
    return a, ev


# ------------------------------------------------------------------- views
def _burst(case):
    """Transfers that make up the suspicious episode: counterfactual drivers, exits and the
    largest own credits/debits."""
    p = case["pack"]
    return list(dict.fromkeys(p["counterfactual"]["removed"] + p["exits"] + p["inflows"][:3] + p["outflows"][:3]))


def _freeze(case):
    """Freeze window: hours from the first suspicious credit (a counterfactual driver, else the
    largest credit) to the last driver/exit transfer seen by the time of the alert."""
    W = world(); acc = case["account"]; p = case["pack"]
    drivers = W.L.loc[p["counterfactual"]["removed"]] if p["counterfactual"]["removed"] else W.L.iloc[0:0]
    ins = drivers[drivers.dst == acc]
    if ins.empty and p["inflows"]:
        ins = W.L.loc[p["inflows"][:1]]
    if ins.empty:
        return None
    first_in = ins.ts.min()
    ev = W.L.loc[list(dict.fromkeys(p["counterfactual"]["removed"] + p["exits"]))] if (p["counterfactual"]["removed"] or p["exits"]) else ins
    ev = ev[(ev.ts >= first_in) & (ev.ts <= first_in + pd.Timedelta(days=7))]
    alert_ts = max(ev.ts.max(), first_in) if len(ev) else first_in
    exits = W.L.loc[p["exits"]] if p["exits"] else W.L.iloc[0:0]
    exits = exits[exits.ts >= first_in]
    return dict(first_inflow=str(first_in), alert_time=str(alert_ts),
                hours_since_first_inflow_at_alert=round((alert_ts - first_in).total_seconds() / 3600, 2),
                inflow_total=round(float(ins.amount.sum()), 2),
                exited_abroad=round(float(exits.amount.sum()), 2), opened_at_epoch=case["opened_at"])


def _rescore(case):
    W = world(); acc = case["account"]
    loc = explain.local_tx(W.tx, acc)
    loc = loc[~loc.txn_id.isin(case["removed"])]
    return round(explain.score_account(W.model, W.cols, loc, acc), 3)


def _graph(case, max_edges=60):
    """Readable money trail: the episode's key transfers plus the largest flows around them.
    max_edges=0 returns the whole flow subgraph."""
    W = world(); acc = case["account"]; sub = case["sub"]
    cf = set(case["pack"]["counterfactual"]["removed"])
    if max_edges:
        core = set(_burst(case)) | set(case["pack"]["inflows"][:8]) | set(case["pack"]["outflows"][:8])
        rest = sub[~sub.txn_id.isin(core)].sort_values("amount", ascending=False).txn_id
        ids = core | set(rest[: max(0, max_edges - len(core))])
    else:
        ids = set(sub.txn_id) | cf
    e = W.L.loc[sorted(ids)].reset_index()
    if max_edges:  # keep only the component connected to the alert account
        import networkx as nx
        G = nx.Graph(); G.add_edges_from(zip(e.src, e.dst))
        comp = nx.node_connected_component(G, acc) if acc in G else {acc}
        e = e[e.src.isin(comp) & e.dst.isin(comp)]
    exits = set(case["pack"]["exits"])
    nodes = {}
    for n in set(e.src) | set(e.dst):
        nodes[n] = dict(id=n, alert=n == acc, foreign=n.startswith("FX"), score=W.score.get(n))
    edges = [dict(id=r.txn_id, source=r.src, target=r.dst, amount=round(float(r.amount), 2), ts=str(r.ts),
                  channel=r.channel, cross_border=int(r.cross_border), counterfactual=r.txn_id in cf,
                  exit=r.txn_id in exits, removed=r.txn_id in case["removed"],
                  own=(r.src == acc or r.dst == acc)) for r in e.itertuples()]
    return dict(nodes=list(nodes.values()), edges=edges)


def case_view(case, max_edges=60):
    p = case["pack"]
    return dict(account=case["account"], status=case["status"], risk=p["risk"], typologies=p["typologies"],
                counterfactual=p["counterfactual"], inflows=p["inflows"], outflows=p["outflows"], exits=p["exits"],
                removed=case["removed"], current_risk=_rescore(case) if case["removed"] else p["risk"],
                freeze=_freeze(case), graph=_graph(case, max_edges), subgraph_edges=int(len(case["sub"])), model=MODEL_VERSION,
                seconds_to_explain=case["seconds_to_explain"])


# --------------------------------------------------------------------- app
app = FastAPI(title="TraceProof demo", version="0.2.0")


class EditIn(BaseModel):
    text: str
    actor: str = "analyst"


class RemoveIn(BaseModel):
    txn_id: str
    restore: bool = False
    actor: str = "analyst"


class DecisionIn(BaseModel):
    decision: str  # approve | reject
    reason: str = ""
    actor: str = "analyst"


class KillIn(BaseModel):
    enabled: bool
    actor: str = "analyst"
    reason: str = ""


@app.get("/api/status")
def status():
    W = world()
    return dict(kill_switch=STATE["kill_switch"], model=MODEL_VERSION, drafter=DRAFTER_VERSION,
                accounts=int(len(set(W.tx.src) | set(W.tx.dst))), transactions=int(len(W.tx)), alerts=W.k,
                audit_entries=len(AUDIT.entries), signing=AUDIT.signing or "none (liboqs not installed)",
                build_seconds=W.build_s, synthetic=True)


@app.get("/api/alerts")
def alerts(k: int | None = None):
    W = world()
    out = []
    for acc, s in W.alerts[: k or W.k]:
        c = CASES.get(acc)
        out.append(dict(account=acc, risk=round(s, 3), status=c["status"] if c else "new",
                        typologies=c["pack"]["typologies"] if c else None))
    return out


@app.get("/api/cases/{acc}")
def case(acc: str, max_edges: int = 60):
    return case_view(get_case(acc), max_edges)


@app.get("/api/cases/{acc}/str")
def str_draft(acc: str):
    c = get_case(acc)
    claims = ensure_draft(c)
    return dict(account=acc, status=c["status"], drafter=DRAFTER_VERSION, kill_switch=STATE["kill_switch"],
                claims=[_public_claim(i, x) for i, x in enumerate(claims)],
                all_verified=all(x["verified"] for x in claims))


@app.post("/api/cases/{acc}/claims/{idx}")
def edit_claim(acc: str, idx: int, body: EditIn):
    c = get_case(acc)
    claims = ensure_draft(c)
    if c["status"] != "open":
        raise HTTPException(409, f"case already {c['status']}")
    if not 0 <= idx < len(claims):
        raise HTTPException(404, "no such claim")
    old = claims[idx]
    asserts, ev = parse_claim_text(body.text, c["original_claims"][idx])
    new = dict(text=body.text, evidence=ev, asserts=asserts, edited=True)
    ok, why = report.check_claim(new, world().L, c["pack"])
    new["verified"], new["verdict"] = bool(ok), why
    claims[idx] = new
    AUDIT.append("claim_edited", actor=body.actor, case=acc, idx=idx, before=old["text"], after=body.text,
                 verified=bool(ok), verdict=why)
    return _public_claim(idx, new)


@app.post("/api/cases/{acc}/remove")
def remove_txn(acc: str, body: RemoveIn):
    c = get_case(acc)
    W = world()
    if body.txn_id not in W.L.index:
        raise HTTPException(404, "unknown transaction")
    before = _rescore(c) if c["removed"] else c["pack"]["risk"]
    if body.restore:
        c["removed"] = [t for t in c["removed"] if t != body.txn_id]
    elif body.txn_id not in c["removed"]:
        c["removed"].append(body.txn_id)
    after = _rescore(c) if c["removed"] else c["pack"]["risk"]
    AUDIT.append("txn_removed", actor=body.actor, case=acc, txn_id=body.txn_id, restore=body.restore,
                 removed=list(c["removed"]), risk_before=before, risk_after=after)
    return dict(account=acc, removed=c["removed"], base_risk=c["pack"]["risk"], risk_before=before,
                risk_after=after, below_threshold=after < 0.5)


@app.post("/api/cases/{acc}/decision")
def decide(acc: str, body: DecisionIn):
    c = get_case(acc)
    if body.decision not in ("approve", "reject"):
        raise HTTPException(422, "decision must be approve or reject")
    if c["status"] != "open":
        raise HTTPException(409, f"case already {c['status']}")
    if body.decision == "approve":
        claims = ensure_draft(c)
        bad = [i for i, x in enumerate(claims) if not x["verified"]]
        if bad:
            raise HTTPException(409, f"cannot approve: claim(s) {bad} failed evidence check")
        c["status"] = "approved"
        AUDIT.append("analyst_approved", actor=body.actor, case=acc, reason=body.reason,
                     claims=[x["text"] for x in claims])
    else:
        if not body.reason.strip():
            raise HTTPException(422, "a reason is required to reject")
        c["status"] = "rejected"
        AUDIT.append("analyst_rejected", actor=body.actor, case=acc, reason=body.reason)
    return dict(account=acc, status=c["status"])


@app.post("/api/kill-switch")
def kill_switch(body: KillIn):
    STATE["kill_switch"] = bool(body.enabled)
    AUDIT.append("kill_switch", actor=body.actor, enabled=STATE["kill_switch"], reason=body.reason)
    return dict(kill_switch=STATE["kill_switch"])


@app.get("/api/audit")
def audit(case: str | None = None):
    ents = AUDIT.for_case(case) if case else AUDIT.entries
    return dict(entries=ents, verify=AUDIT.verify(), signing=AUDIT.signing)


@app.get("/api/audit/verify")
def audit_verify():
    return AUDIT.verify()


@app.get("/api/audit/tamper-demo")
def tamper_demo(seq: int = 0):
    """Show what happens if someone edits a past entry. Works on a COPY; the real log is untouched."""
    ents = copy.deepcopy(AUDIT.entries)
    if not ents:
        raise HTTPException(404, "audit log is empty")
    seq = max(0, min(seq, len(ents) - 1))
    ents[seq]["actor"] = "intruder"
    return dict(tampered_seq=seq, verify=verify_chain(ents), real_log=AUDIT.verify())


@app.get("/api/cases/{acc}/replay")
def replay(acc: str):
    """Regulator replay: every recorded step for this case, with the chain check and the
    final claim set re-verified against the ledger right now."""
    c = get_case(acc)
    claims = c["claims"]
    recheck = None
    if claims is not None:
        recheck = [dict(idx=i, text=x["text"], recorded=x["verdict"],
                        now=report.check_claim(x, world().L, c["pack"])[1]) for i, x in enumerate(claims)]
    return dict(account=acc, status=c["status"], model=MODEL_VERSION, drafter=DRAFTER_VERSION,
                events=AUDIT.for_case(acc), chain=AUDIT.verify(), recheck=recheck,
                evidence_pack={k: v for k, v in c["pack"].items()})


UI = ROOT / "ui"
app.mount("/ui", StaticFiles(directory=UI), name="ui")


@app.get("/")
def index():
    return FileResponse(UI / "index.html")
