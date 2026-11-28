import copy, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pandas as pd
from traceproof import report

L = pd.DataFrame([dict(txn_id="T1", src="A", dst="B", amount=100.0, ts=pd.Timestamp("2026-10-01 10:00"), channel="UPI", cross_border=0),
                  dict(txn_id="T2", src="B", dst="FX1", amount=95.0, ts=pd.Timestamp("2026-10-01 11:00"), channel="SWIFT", cross_border=1)])
PACK = dict(account="B", inflows=["T1"], outflows=["T2"], exits=["T2"], typologies=["cross_border_exit"],
            counterfactual=dict(base=0.9, after=0.1, removed=["T1"]))
IDX = L.set_index("txn_id")

def claims():
    return report.draft_str(PACK, L)

def test_clean_draft_verifies():
    assert all(report.check_claim(c, IDX, PACK)[0] for c in claims())

def test_fabricated_id_rejected():
    c = copy.deepcopy(claims()[0]); c["evidence"] = ["T999"]
    assert not report.check_claim(c, IDX, PACK)[0]

def test_wrong_amount_rejected():
    c = next(c for c in claims() if c["asserts"]["kind"] == "txn"); c = copy.deepcopy(c); c["asserts"]["amount"] *= 2
    assert not report.check_claim(c, IDX, PACK)[0]

def test_unsupported_claim_rejected():
    assert not report.check_claim(dict(text="x", evidence=[], asserts={}), IDX, PACK)[0]
