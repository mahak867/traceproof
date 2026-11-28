"""LLM drafter: an open-weights instruct model (run locally on CPU) drafts STR claims
in the same schema that report.check_claim() verifies, plus a short free-text narrative.

Nothing here trusts the model: claims go through the deterministic checker, and the
narrative is scanned for IDs / amounts that do not appear in the evidence.
"""
from __future__ import annotations
import json
import re

import pandas as pd

MAX_ROWS_PER_SIDE = 6

SYSTEM = ("You are an AML analyst assistant drafting a suspicious transaction report. "
          "Use ONLY the facts given. Never invent transaction IDs, accounts, amounts or dates.")

SCHEMA_HELP = """Output a JSON array of claims and nothing else. Each claim is an object:
{"text": "<one sentence>", "evidence": ["<txn_id>", ...], "asserts": {...}}
Allowed "asserts" forms:
- {"kind":"txn","txn_id":ID,"src":ACC,"dst":ACC,"amount":NUMBER,"ts":"YYYY-MM-DD HH:MM:SS","channel":CH}  (evidence = [ID]; add "cross_border":1 for an overseas transfer)
- {"kind":"aggregate_in","account":ACC,"count":N,"total":NUMBER}  (evidence = the inflow IDs counted, all with dst=ACC)
- {"kind":"aggregate_out","account":ACC,"count":N,"total":NUMBER}  (evidence = the outflow IDs counted, all with src=ACC)
- {"kind":"counterfactual","base":NUMBER,"after":NUMBER}  (evidence = the removed IDs)
- {"kind":"typology","tags":[TAG,...]}  (evidence = relevant IDs; only detected tags)
"asserts" must be ONE object (not a list). Copy IDs, accounts, amounts and timestamps exactly from the table.
Example (for a different, made-up account):
[{"text": "ACC09999 received 2 credits totalling Rs 300.00.", "evidence": ["TXN0000001", "TXN0000002"],
  "asserts": {"kind": "aggregate_in", "account": "ACC09999", "count": 2, "total": 300.00}},
 {"text": "On 2026-10-02 09:15, Rs 290.00 moved from ACC09999 to FX001 via SWIFT.", "evidence": ["TXN0000003"],
  "asserts": {"kind": "txn", "txn_id": "TXN0000003", "src": "ACC09999", "dst": "FX001", "amount": 290.00,
              "ts": "2026-10-02 09:15:00", "channel": "SWIFT", "cross_border": 1}}]
Write 4 to 7 claims."""


def evidence_rows(pack, ledger_idx: pd.DataFrame):
    ids = (pack["inflows"][:MAX_ROWS_PER_SIDE] + pack["outflows"][:MAX_ROWS_PER_SIDE]
           + pack["exits"][:3] + pack["counterfactual"]["removed"])
    ids = list(dict.fromkeys(i for i in ids if i in ledger_idx.index))
    return ids, ledger_idx.loc[ids]


def serialise(pack, rows: pd.DataFrame):
    lines = ["txn_id|src|dst|amount|ts|channel|cross_border"]
    for tid, r in rows.iterrows():
        lines.append(f"{tid}|{r.src}|{r.dst}|{r.amount:.2f}|{r.ts}|{r.channel}|{int(r.cross_border)}")
    inflows = [i for i in pack["inflows"][:MAX_ROWS_PER_SIDE] if i in rows.index]
    outflows = [i for i in pack["outflows"][:MAX_ROWS_PER_SIDE] if i in rows.index]
    cf = pack["counterfactual"]
    meta = (f"Alerted account: {pack['account']}\nModel risk: {pack['risk']}\n"
            f"Detected typologies: {pack['typologies']}\n"
            f"Inflow IDs: {inflows}\nOutflow IDs: {outflows}\nCross-border exit IDs: {pack['exits'][:3]}\n"
            f"Counterfactual: removing {cf['removed']} changes risk from {cf['base']} to {cf['after']}")
    return meta + "\nTransactions:\n" + "\n".join(lines)


def parse_claims(text: str):
    """Extract a list of claim dicts from raw model output.
    Returns (claims, n_malformed). Malformed = items that are not valid claim objects,
    or 1 if no JSON array could be parsed at all."""
    t = re.sub(r"```(?:json)?", "", text)
    start = t.find("[")
    if start < 0:
        return [], 1
    data = None
    end = t.rfind("]")
    while end > start:
        try:
            data = json.loads(t[start:end + 1]); break
        except json.JSONDecodeError:
            end = t.rfind("]", start, end)
    if data is None:  # truncated output: salvage complete top-level objects
        data, depth, s, ins, esc = [], 0, None, False, False
        for i, ch in enumerate(t[start + 1:], start + 1):
            if ins:
                esc = (ch == "\\" and not esc)
                if ch == '"' and not esc:
                    ins = False
                continue
            if ch == '"':
                ins = True
            elif ch == "{":
                s = i if depth == 0 else s; depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0 and s is not None:
                    try:
                        data.append(json.loads(t[s:i + 1]))
                    except json.JSONDecodeError:
                        data.append(None)
        if not data:
            return [], 1
        bad_tail = 1  # the truncated remainder counts as one malformed claim
    else:
        bad_tail = 0
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return [], 1
    good, bad = [], bad_tail
    for c in data:
        # lenient: a single-element list of asserts is unwrapped (common small-model slip)
        if isinstance(c, dict) and isinstance(c.get("asserts"), list) and len(c["asserts"]) == 1:
            c["asserts"] = c["asserts"][0]
        if (isinstance(c, dict) and isinstance(c.get("asserts"), dict)
                and isinstance(c.get("evidence", []), list) and isinstance(c.get("text", ""), str)):
            c["evidence"] = [str(e) for e in c.get("evidence", [])]
            good.append(c)
        else:
            bad += 1
    return good, bad


def safe_check(c, ledger_idx, pack, check):
    try:
        return check(c, ledger_idx, pack)
    except Exception as e:  # missing keys, wrong types: the claim fails
        return False, f"malformed asserts ({type(e).__name__})"


ID_RE = re.compile(r"\b(?:TXN\d{7}|ACC\d{5}|FX\d{3})\b")
NUM_RE = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+\.\d+|\d{3,})(?![\w])")


def unsupported_mentions(text: str, pack, rows: pd.DataFrame):
    """Return (n_mentions, unsupported list) for IDs and amounts in free text."""
    ids_ok = set(rows.index) | set(rows.src) | set(rows.dst) | {pack["account"]}
    amts = list(rows.amount.astype(float))
    ins = [i for i in pack["inflows"][:MAX_ROWS_PER_SIDE] if i in rows.index]
    outs = [i for i in pack["outflows"][:MAX_ROWS_PER_SIDE] if i in rows.index]
    amts += [rows.loc[ins].amount.sum(), rows.loc[outs].amount.sum(),
             rows.loc[pack["inflows"]].amount.sum() if set(pack["inflows"]) <= set(rows.index) else 0]
    cf = pack["counterfactual"]
    small_ok = {cf["base"], cf["after"], pack["risk"], len(ins), len(outs), len(pack["inflows"]),
                len(pack["outflows"]), len(cf["removed"])}
    mentions, bad = 0, []
    for m in ID_RE.findall(text):
        mentions += 1
        if m not in ids_ok:
            bad.append(m)
    scrub = ID_RE.sub(" ", text)
    scrub = re.sub(r"\b\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?", " ", scrub)  # dates checked below
    for m in NUM_RE.findall(scrub):
        v = float(m.replace(",", ""))
        if 1900 <= v <= 2100 and "." not in m:  # a year
            continue
        mentions += 1
        if not any(abs(v - a) <= 1 for a in amts) and v not in small_ok:
            bad.append(m)
    days = {str(t)[:10] for t in rows.ts}
    for d in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text):
        mentions += 1
        if d not in days:
            bad.append(d)
    return mentions, bad


class LLMDrafter:
    def __init__(self, model_id="Qwen/Qwen2.5-1.5B-Instruct", threads=4, seed=0):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        torch.manual_seed(seed); torch.set_num_threads(threads)
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(model_id)
        self.model = AutoModelForCausalLM.from_pretrained(model_id, dtype=torch.float32)
        self.model.eval(); self.model_id = model_id

    def _gen(self, user, max_new_tokens):
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
        ids = self.tok.apply_chat_template(msgs, add_generation_prompt=True, return_tensors="pt", return_dict=True)
        with self.torch.no_grad():
            out = self.model.generate(**ids, max_new_tokens=max_new_tokens, do_sample=False)
        return self.tok.decode(out[0, ids["input_ids"].shape[1]:], skip_special_tokens=True)

    def draft(self, pack, ledger_idx, max_new_tokens=520):
        ids, rows = evidence_rows(pack, ledger_idx)
        ctx = serialise(pack, rows)
        raw = self._gen(ctx + "\n\n" + SCHEMA_HELP, max_new_tokens)
        claims, n_bad = parse_claims(raw)
        narrative = self._gen(ctx + "\n\nWrite a 2-3 sentence plain-English summary of why this account is "
                                    "suspicious, citing specific transaction IDs and amounts.", 120)
        return dict(raw=raw, claims=claims, malformed=n_bad, narrative=narrative.strip(), rows=rows)
