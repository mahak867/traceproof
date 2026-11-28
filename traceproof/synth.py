"""Synthetic transaction generator with injected money-laundering typologies.

Typologies follow those used in IBM AMLworld (Altman et al., NeurIPS 2023):
fan-in, fan-out, cycle, scatter-gather, plus a rapid pass-through chain that
ends in a cross-border exit (the scam -> mules -> abroad corridor).
All data is SYNTHETIC.
"""
from __future__ import annotations
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pandas as pd

START = datetime(2026, 10, 1)
CHANNELS = ["UPI", "IMPS", "NEFT"]


@dataclass
class Gen:
    n_accounts: int = 5000
    n_background: int = 60000
    n_patterns: int = 120
    seed: int = 7
    hard: bool = False  # camouflaged laundering + legit fast-forwarding accounts
    rows: list = field(default_factory=list)
    mule: set = field(default_factory=set)
    cases: list = field(default_factory=list)

    def __post_init__(self):
        self.rng = random.Random(self.seed)
        self.accounts = [f"ACC{i:05d}" for i in range(self.n_accounts)]
        self.foreign = [f"FX{i:03d}" for i in range(60)]
        self.tid = 0

    def _tx(self, src, dst, amt, ts, laundering=0, channel=None, xb=0, case=None):
        self.tid += 1
        self.rows.append(dict(
            txn_id=f"TXN{self.tid:07d}", src=src, dst=dst, amount=round(amt, 2),
            ts=ts, channel=channel or self.rng.choice(CHANNELS), cross_border=xb,
            laundering=laundering, case_id=case))

    def background(self):
        r = self.rng
        # heavy-tailed activity, some legit high-volume accounts (merchants, payroll)
        merchants = r.sample(self.accounts, 80)
        payroll = r.sample(self.accounts, 20)
        for _ in range(self.n_background):
            ts = START + timedelta(minutes=r.randint(0, 60 * 24 * 60))
            kind = r.random()
            if kind < 0.35:
                self._tx(r.choice(self.accounts), r.choice(merchants), r.lognormvariate(6.5, 1.0), ts)
            elif kind < 0.45:
                self._tx(r.choice(payroll), r.choice(self.accounts), r.lognormvariate(10.5, 0.4), ts, channel="NEFT")
            elif kind < 0.47:  # legit remittances abroad
                self._tx(r.choice(self.accounts), r.choice(self.foreign), r.lognormvariate(11, 0.8), ts, channel="SWIFT", xb=1)
            else:
                self._tx(r.choice(self.accounts), r.choice(self.accounts), r.lognormvariate(7.5, 1.3), ts)
        if self.hard:
            # legitimate look-alikes: rent collectors, family pooling, small aggregators
            for fw in r.sample(self.accounts, 250):
                for _ in range(r.randint(1, 4)):
                    ts = START + timedelta(minutes=r.randint(0, 60 * 24 * 58))
                    srcs = r.sample(self.accounts, r.randint(3, 10)); tot = 0
                    for s_ in srcs:
                        a = r.lognormvariate(9.5, 0.6); tot += a
                        self._tx(s_, fw, a, ts); ts += timedelta(minutes=r.randint(5, 120))
                    self._tx(fw, r.choice(self.accounts + self.foreign[:5]), tot * r.uniform(.85, 1), ts + timedelta(minutes=r.randint(10, 300)))

    def _pick(self, k):
        accs = self.rng.sample(self.accounts, k)
        return accs

    def patterns(self):
        r = self.rng
        slow = 12 if self.hard else 1  # hard mode: holds up to ~1 day instead of minutes
        kinds = ["fan_in", "fan_out", "cycle", "scatter_gather", "exit_chain"]
        for c in range(self.n_patterns):
            kind = kinds[c % len(kinds)]
            case = f"CASE{c:04d}"
            t = START + timedelta(minutes=r.randint(0, 60 * 24 * 55))
            amt = r.uniform(3e5, 4e6)
            members = []
            if kind == "fan_in":
                victims = self._pick(r.randint(6, 14)); hub = self._pick(1)[0]
                for v in victims:
                    t += timedelta(minutes=r.randint(5, 90 * slow)); self._tx(v, hub, amt / len(victims), t, 1, case=case)
                members = [hub]
            elif kind == "fan_out":
                hub = self._pick(1)[0]; outs = self._pick(r.randint(6, 14))
                for o in outs:
                    t += timedelta(minutes=r.randint(2, 30 * slow)); self._tx(hub, o, amt / len(outs), t, 1, case=case)
                members = [hub] + outs
            elif kind == "cycle":
                ring = self._pick(r.randint(4, 7))
                for i in range(len(ring)):
                    t += timedelta(minutes=r.randint(10, 120 * slow)); self._tx(ring[i], ring[(i + 1) % len(ring)], amt * r.uniform(.93, .99), t, 1, case=case)
                members = ring
            elif kind == "scatter_gather":
                s, g = self._pick(2); mids = self._pick(r.randint(4, 9))
                for m in mids:
                    t += timedelta(minutes=r.randint(2, 40 * slow)); self._tx(s, m, amt / len(mids), t, 1, case=case)
                for m in mids:
                    t += timedelta(minutes=r.randint(2, 40 * slow)); self._tx(m, g, amt / len(mids) * .97, t, 1, case=case)
                members = [s, g] + mids
            else:  # exit_chain: victims -> collector -> 3-6 hop chain -> foreign
                victims = self._pick(r.randint(3, 8)); chain = self._pick(r.randint(3, 6))
                for v in victims:
                    t += timedelta(minutes=r.randint(5, 60 * slow)); self._tx(v, chain[0], amt / len(victims), t, 1, case=case)
                cur = amt
                for a, b in zip(chain, chain[1:]):
                    cur *= r.uniform(.95, .99); t += timedelta(minutes=r.randint(3, 45 * slow)); self._tx(a, b, cur, t, 1, case=case)
                t += timedelta(minutes=r.randint(3, 45 * slow))
                self._tx(chain[-1], r.choice(self.foreign), cur * .98, t, 1, channel="SWIFT", xb=1, case=case)
                members = chain
            self.mule.update(members)
            self.cases.append(dict(case_id=case, typology=kind, members=members))

    def build(self):
        self.background(); self.patterns()
        df = pd.DataFrame(self.rows).sort_values("ts").reset_index(drop=True)
        labels = pd.DataFrame({"account": self.accounts})
        labels["mule"] = labels.account.isin(self.mule).astype(int)
        return df, labels, pd.DataFrame(self.cases)
