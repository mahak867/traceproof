import copy, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from traceproof.audit import AuditLog, verify, GENESIS


def make(tmp_path=None):
    log = AuditLog(tmp_path / "a.jsonl" if tmp_path else None)
    log.append("alert_opened", case="ACC1", risk=0.97)
    log.append("str_drafted", case="ACC1", claims=5)
    log.append("claim_edited", actor="analyst", case="ACC1", idx=2, verdict="amount mismatch")
    log.append("analyst_approved", actor="analyst", case="ACC1")
    return log


def test_valid_chain():
    log = make()
    r = log.verify()
    assert r["valid"] and r["length"] == 4 and log.entries[0]["prev_hash"] == GENESIS


def test_detects_edited_contents():
    log = make(); log.entries[1]["data"]["claims"] = 99
    r = log.verify(); assert not r["valid"] and r["bad_index"] == 1


def test_detects_recomputed_hash_breaks_next_link():
    from traceproof.audit import entry_hash
    log = make(); e = log.entries[1]; e["data"]["claims"] = 99
    e["hash"] = entry_hash(e["prev_hash"], {k: v for k, v in e.items() if k not in ("hash", "sig")})
    r = log.verify(); assert not r["valid"] and r["bad_index"] == 2


def test_detects_deletion_and_reorder():
    log = make(); ents = copy.deepcopy(log.entries); del ents[1]
    assert not verify(ents)["valid"]
    ents = copy.deepcopy(log.entries); ents[1], ents[2] = ents[2], ents[1]
    assert not verify(ents)["valid"]


def test_unknown_event_rejected():
    with pytest.raises(ValueError):
        AuditLog().append("delete_everything")


def test_persists_and_reloads(tmp_path):
    make(tmp_path)
    again = AuditLog(tmp_path / "a.jsonl")
    assert len(again.entries) == 4 and again.verify()["valid"]
    again.append("kill_switch", enabled=True)
    assert AuditLog(tmp_path / "a.jsonl").verify()["valid"]
