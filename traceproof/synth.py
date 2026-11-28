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
    # adversarial attacks, applied ONLY to laundering patterns (all off by default).
    # They draw from a separate RNG so the background ledger and base patterns are
    # identical to the clean ledger with the same seed.
    structuring: bool = False  # split each laundering transfer into 3-8 smaller ones over time
    extra_hops: bool = False   # insert 2-3 extra intermediary mules in chains / fan-outs
    jitter: bool = False       # hold funds 1-5 days before forwarding
    mimicry: bool = False      # launderers also make normal-looking background transactions
    attack_seed: int = 0
    rows: list = field(default_factory=list)
    mule: set = field(default_factory=set)
    cases: list = field(default_factory=list)

    def __post_init__(self):
        self.rng = random.Random(self.seed)
        self.accounts = [f"ACC{i:05d}" for i in range(self.n_accounts)]
        self.foreign = [f"FX{i:03d}" for i in range(60)]
        self.tid = 0
        self.arng = random.Random(f"attack-{self.seed}-{self.attack_seed}")
        self.merchants = []

    def _ltx(self, src, dst, amt, ts, case, channel=None, xb=0):
        """Emit one laundering transfer, applying the enabled attacks."""
        a = self.arng
        if self.jitter and src in self._recv:  # forwarding received funds: hold 1-5 days
            self._shift += timedelta(minutes=a.uniform(1, 5) * 1440)
        ts = ts + self._shift
        self._recv.add(dst)
        if not self.structuring:
            self._tx(src, dst, amt, ts, 1, channel=channel, xb=xb, case=case); return
        n = a.randint(3, 8)
        w = [a.uniform(0.5, 1.5) for _ in range(n)]; tot = sum(w)
        for i, wi in enumerate(w):
            if i:  # spread the pieces over time; later transfers are pushed back too
                gap = timedelta(minutes=a.randint(30, 600)); ts += gap; self._shift += gap
            self._tx(src, dst, amt * wi / tot, ts, 1, channel=channel, xb=xb, case=case)

    def _route(self, src, dst, amt, ts, case, channel=None, xb=0):
        """Laundering transfer src->dst, optionally via 2-3 fresh intermediary mules."""
        if not self.extra_hops:
            self._ltx(src, dst, amt, ts, case, channel, xb); return []
        hops = self.arng.sample(self.accounts, self.arng.randint(2, 3))
        path, cur = [src] + hops + [dst], amt
        for a_, b_ in zip(path, path[1:]):
            last = b_ == dst
            self._ltx(a_, b_, cur, ts, case, channel if last else None, xb if last else 0)
            cur *= self.arng.uniform(.96, .99); self._shift += timedelta(minutes=self.arng.randint(3, 60))
        return hops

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
        self.merchants = merchants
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
            self._shift, self._recv = timedelta(0), set()
            if kind == "fan_in":
                victims = self._pick(r.randint(6, 14)); hub = self._pick(1)[0]
                for v in victims:
                    t += timedelta(minutes=r.randint(5, 90 * slow)); self._ltx(v, hub, amt / len(victims), t, case)
                members = [hub]
            elif kind == "fan_out":
                hub = self._pick(1)[0]; outs = self._pick(r.randint(6, 14))
                src, hops = hub, []
                if self.extra_hops:  # hub -> 2-3 layering mules -> fan-out
                    hops = self.arng.sample(self.accounts, self.arng.randint(2, 3))
                    cur = amt
                    for a_, b_ in zip([hub] + hops, hops):
                        self._ltx(a_, b_, cur, t, case); cur *= self.arng.uniform(.97, .99)
                        self._shift += timedelta(minutes=self.arng.randint(3, 60))
                    src = hops[-1]
                for o in outs:
                    t += timedelta(minutes=r.randint(2, 30 * slow)); self._ltx(src, o, amt / len(outs), t, case)
                members = [hub] + hops + outs
            elif kind == "cycle":
                ring = self._pick(r.randint(4, 7))
                for i in range(len(ring)):
                    t += timedelta(minutes=r.randint(10, 120 * slow)); self._ltx(ring[i], ring[(i + 1) % len(ring)], amt * r.uniform(.93, .99), t, case)
                members = ring
            elif kind == "scatter_gather":
                s, g = self._pick(2); mids = self._pick(r.randint(4, 9))
                for m in mids:
                    t += timedelta(minutes=r.randint(2, 40 * slow)); self._ltx(s, m, amt / len(mids), t, case)
                for m in mids:
                    t += timedelta(minutes=r.randint(2, 40 * slow)); self._ltx(m, g, amt / len(mids) * .97, t, case)
                members = [s, g] + mids
            else:  # exit_chain: victims -> collector -> 3-6 hop chain -> foreign
                victims = self._pick(r.randint(3, 8)); chain = self._pick(r.randint(3, 6))
                for v in victims:
                    t += timedelta(minutes=r.randint(5, 60 * slow)); self._ltx(v, chain[0], amt / len(victims), t, case)
                cur = amt; hops = []
                link = self.arng.randrange(len(chain) - 1) if self.extra_hops else -1
                for i, (a, b) in enumerate(zip(chain, chain[1:])):
                    cur *= r.uniform(.95, .99); t += timedelta(minutes=r.randint(3, 45 * slow))
                    if i == link: hops = self._route(a, b, cur, t, case)
                    else: self._ltx(a, b, cur, t, case)
                t += timedelta(minutes=r.randint(3, 45 * slow))
                self._ltx(chain[-1], r.choice(self.foreign), cur * .98, t, case, channel="SWIFT", xb=1)
                members = chain + hops
            self.mule.update(members)
            self.cases.append(dict(case_id=case, typology=kind, members=members))
        if self.mimicry:
            self._mimic()

    def _mimic(self):
        """Each mule also makes everyday-looking transactions (shopping, salary-like
        credits, P2P) spread over the 60 days, labelled as non-laundering."""
        a = self.arng
        for m in sorted(self.mule):
            for _ in range(a.randint(10, 30)):
                ts = START + timedelta(minutes=a.randint(0, 60 * 24 * 60)); k = a.random()
                if k < 0.4:
                    self._tx(m, a.choice(self.merchants), a.lognormvariate(6.5, 1.0), ts, channel=a.choice(CHANNELS))
                elif k < 0.7:
                    self._tx(a.choice(self.accounts), m, a.lognormvariate(7.5, 1.3), ts, channel=a.choice(CHANNELS))
                else:
                    self._tx(m, a.choice(self.accounts), a.lognormvariate(7.5, 1.3), ts, channel=a.choice(CHANNELS))

    def build(self):
        self.background(); self.patterns()
        df = pd.DataFrame(self.rows).sort_values("ts").reset_index(drop=True)
        labels = pd.DataFrame({"account": self.accounts})
        labels["mule"] = labels.account.isin(self.mule).astype(int)
        return df, labels, pd.DataFrame(self.cases)
