import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pandas as pd
from traceproof.llm_draft import parse_claims, unsupported_mentions

GOOD = '{"text": "t", "evidence": ["T1"], "asserts": {"kind": "typology", "tags": ["fan_in"]}}'


def test_clean_array():
    c, bad = parse_claims("[" + GOOD + "]")
    assert len(c) == 1 and bad == 0


def test_code_fence_and_prose():
    c, bad = parse_claims("Here you go:\n```json\n[" + GOOD + "," + GOOD + "]\n```\nDone [x].")
    assert len(c) == 2 and bad == 0


def test_truncated_salvages_complete_objects():
    c, bad = parse_claims("[" + GOOD + ', {"text": "cut off", "evid')
    assert len(c) == 1 and bad == 1


def test_garbage_is_one_failure():
    assert parse_claims("I cannot help with that.") == ([], 1)


def test_wrong_shapes_counted():
    c, bad = parse_claims('[1, {"text": "no asserts"}, ' + GOOD + "]")
    assert len(c) == 1 and bad == 2


def test_unsupported_mentions():
    rows = pd.DataFrame([dict(src="A", dst="ACC00001", amount=100.0, ts=pd.Timestamp("2026-10-01 10:00"),
                              channel="UPI", cross_border=0)], index=["TXN0000001"])
    pack = dict(account="ACC00001", risk=0.9, inflows=["TXN0000001"], outflows=[], exits=[],
                counterfactual=dict(base=0.9, after=0.1, removed=["TXN0000001"]))
    m, bad = unsupported_mentions("TXN0000001 sent Rs 100.00 to ACC00001; TXN0000999 sent 5,000.", pack, rows)
    assert m == 5 and sorted(bad) == ["5,000", "TXN0000999"]


def test_single_element_asserts_list_unwrapped():
    c, bad = parse_claims('[{"text": "t", "evidence": ["T1"], "asserts": [{"kind": "typology", "tags": []}]}]')
    assert bad == 0 and c[0]["asserts"]["kind"] == "typology"
