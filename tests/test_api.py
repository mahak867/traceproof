"""End-to-end tests of the demo API (FastAPI TestClient). Uses an in-memory audit log."""
import os, sys
from pathlib import Path
os.environ["TRACEPROOF_AUDIT_PATH"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import re
import pytest
from fastapi.testclient import TestClient
from api import main
from api.main import app

C = TestClient(app)


@pytest.fixture(scope="module")
def alerts():
    a = C.get("/api/alerts").json()
    assert len(a) == main.world().k > 0
    return [x["account"] for x in a]


@pytest.fixture(autouse=True)
def _kill_off():
    main.STATE["kill_switch"] = False
    yield
    main.STATE["kill_switch"] = False


def test_index_and_static():
    assert C.get("/").status_code == 200 and "TraceProof" in C.get("/").text
    assert C.get("/ui/cytoscape.min.js").status_code == 200
    assert C.get("/ui/app.js").status_code == 200


def test_status():
    s = C.get("/api/status").json()
    assert s["synthetic"] and s["transactions"] > 50000 and "kill_switch" in s


def test_alerts_topk(alerts):
    a = C.get("/api/alerts?k=5").json()
    assert len(a) == 5 and a[0]["risk"] >= a[-1]["risk"]


def test_case(alerts):
    c = C.get(f"/api/cases/{alerts[0]}").json()
    assert c["account"] == alerts[0] and 0 <= c["risk"] <= 1
    ids = {n["id"] for n in c["graph"]["nodes"]}
    assert alerts[0] in ids and any(n["alert"] for n in c["graph"]["nodes"])
    assert all(e["source"] in ids and e["target"] in ids for e in c["graph"]["edges"])
    edge_ids = {e["id"] for e in c["graph"]["edges"]}
    assert set(c["counterfactual"]["removed"]) <= edge_ids
    assert c["freeze"]["hours_since_first_inflow_at_alert"] >= 0
    assert C.get("/api/cases/NOPE").status_code == 404


def test_str_all_verified(alerts):
    s = C.get(f"/api/cases/{alerts[0]}/str").json()
    assert s["claims"] and s["all_verified"]


def test_edit_claim_amount_rejected_then_restored(alerts):
    acc = alerts[1]
    s = C.get(f"/api/cases/{acc}/str").json()
    c = next(x for x in s["claims"] if x["kind"] == "txn")
    bad = re.sub(r"Rs [\d,]+\.\d+", "Rs 9,999,999.00", c["text"], count=1)
    r = C.post(f"/api/cases/{acc}/claims/{c['idx']}", json=dict(text=bad)).json()
    assert not r["verified"] and r["verdict"] == "amount mismatch"
    r = C.post(f"/api/cases/{acc}/claims/{c['idx']}", json=dict(text=c["text"])).json()
    assert r["verified"]
    agg = next(x for x in s["claims"] if x["kind"] == "aggregate_in")
    r = C.post(f"/api/cases/{acc}/claims/{agg['idx']}", json=dict(text=re.sub(r"received \d+", "received 99", agg["text"]))).json()
    assert not r["verified"] and r["verdict"] == "count mismatch"
    typ = next((x for x in s["claims"] if x["kind"] == "typology"), None)
    if typ:
        r = C.post(f"/api/cases/{acc}/claims/{typ['idx']}", json=dict(text=typ["text"][:-1] + ", structuring.")).json()
        assert r["verdict"] == "pattern not detected"
    # approval is blocked while a claim is red
    assert C.post(f"/api/cases/{acc}/decision", json=dict(decision="approve")).status_code == 409
    assert C.post(f"/api/cases/{acc}/claims/99", json=dict(text="x")).status_code == 404


def test_remove_and_rescore(alerts):
    acc = alerts[2]
    c = C.get(f"/api/cases/{acc}").json()
    out = None
    for t in c["counterfactual"]["removed"]:
        out = C.post(f"/api/cases/{acc}/remove", json=dict(txn_id=t)).json()
    assert out["risk_after"] == pytest.approx(c["counterfactual"]["after"], abs=1e-3)
    back = C.post(f"/api/cases/{acc}/remove", json=dict(txn_id=c["counterfactual"]["removed"][0], restore=True)).json()
    assert c["counterfactual"]["removed"][0] not in back["removed"]
    assert C.post(f"/api/cases/{acc}/remove", json=dict(txn_id="TXN_FAKE")).status_code == 404


def test_approve_and_reject(alerts):
    a, b = alerts[3], alerts[4]
    C.get(f"/api/cases/{a}/str")
    assert C.post(f"/api/cases/{a}/decision", json=dict(decision="approve")).json()["status"] == "approved"
    assert C.post(f"/api/cases/{a}/decision", json=dict(decision="approve")).status_code == 409
    assert C.post(f"/api/cases/{b}/decision", json=dict(decision="reject")).status_code == 422
    assert C.post(f"/api/cases/{b}/decision", json=dict(decision="reject", reason="weak link")).json()["status"] == "rejected"


def test_kill_switch_blocks_drafting(alerts):
    acc = alerts[5]
    assert C.post("/api/kill-switch", json=dict(enabled=True)).json()["kill_switch"]
    assert C.get(f"/api/cases/{acc}/str").status_code == 423
    assert C.get(f"/api/cases/{acc}").status_code == 200  # investigation still works
    C.post("/api/kill-switch", json=dict(enabled=False))
    assert C.get(f"/api/cases/{acc}/str").status_code == 200


def test_audit_and_verify(alerts):
    r = C.get("/api/audit").json()
    events = {e["event"] for e in r["entries"]}
    assert {"alert_opened", "str_drafted", "claim_checked", "claim_edited", "txn_removed",
            "analyst_approved", "analyst_rejected", "kill_switch"} <= events
    assert r["verify"]["valid"] and C.get("/api/audit/verify").json()["valid"]
    t = C.get("/api/audit/tamper-demo?seq=1").json()
    assert not t["verify"]["valid"] and t["real_log"]["valid"]


def test_replay(alerts):
    r = C.get(f"/api/cases/{alerts[3]}/replay").json()
    assert r["status"] == "approved" and r["chain"]["valid"]
    assert [e["event"] for e in r["events"]][:3] == ["alert_opened", "str_drafted", "claim_checked"]
    assert all(x["now"] == "verified" for x in r["recheck"])


def test_kill_switch_also_blocks_editing_and_approval(alerts):
    acc = alerts[6]
    C.get(f"/api/cases/{acc}/str")  # drafted while AI is on
    C.post("/api/kill-switch", json=dict(enabled=True))
    assert C.get(f"/api/cases/{acc}/str").status_code == 423
    assert C.post(f"/api/cases/{acc}/claims/0", json=dict(text="x")).status_code == 423
    assert C.post(f"/api/cases/{acc}/decision", json=dict(decision="approve")).status_code == 423
    # a human can still reject an AI draft while the AI is halted
    assert C.post(f"/api/cases/{acc}/decision", json=dict(decision="reject", reason="halted")).status_code == 200


def test_every_decision_is_audited_with_actor(alerts):
    acc = alerts[7]
    C.get(f"/api/cases/{acc}/str")
    C.post(f"/api/cases/{acc}/decision", json=dict(decision="approve", actor="asha", reason="ok"))
    ev = [e for e in C.get("/api/audit").json()["entries"] if e["case"] == acc and e["event"] == "analyst_approved"]
    assert len(ev) == 1 and ev[0]["actor"] == "asha"


def test_kill_switch_and_decisions_survive_restart(tmp_path):
    from traceproof.audit import AuditLog
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append("kill_switch", actor="a", enabled=True, reason="halt")
    log.append("alert_opened", case="ACC1")
    log.append("analyst_approved", actor="a", case="ACC1", reason="", claims=[])
    reloaded = AuditLog(tmp_path / "audit.jsonl")
    assert main._last_kill_switch(reloaded.entries) is True
    log.append("kill_switch", actor="a", enabled=False, reason="ok")
    assert main._last_kill_switch(AuditLog(tmp_path / "audit.jsonl").entries) is False
    assert main._last_kill_switch([]) is False


def test_decision_is_restored_from_audit_after_restart(alerts):
    acc = alerts[8]
    C.get(f"/api/cases/{acc}/str")
    C.post(f"/api/cases/{acc}/decision", json=dict(decision="approve"))
    main.CASES.pop(acc)  # simulate a restart: in-memory cases are gone, audit log remains
    assert C.get(f"/api/cases/{acc}").json()["status"] == "approved"
    assert C.post(f"/api/cases/{acc}/decision", json=dict(decision="approve")).status_code == 409
