"""Adversarial robustness of the graph-feature GBM detector (hard mode).

Train on a clean hard-mode ledger (as run_experiment.py does), then score the same
test accounts on ledgers where the launderers adapt: structuring, extra hops,
timing jitter, mimicry, and all combined. Attacks touch only laundering patterns.

Defence tried: attack-augmented training (add training-account rows from a second,
independently attacked ledger with all attacks combined).

Usage: python scripts/adversarial.py [seeds...]   (default: 1 2 3)
Writes results/adversarial.json and results/fig/adversarial.png.
"""
import json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

from traceproof.synth import Gen
from traceproof.features import account_features, OWN
from traceproof import detect

SEEDS = [int(s) for s in sys.argv[1:]] or [1, 2, 3]
ALL_ON = dict(structuring=True, extra_hops=True, jitter=True, mimicry=True)
ATTACKS = {"none": {}, "structuring": dict(structuring=True), "extra_hops": dict(extra_hops=True),
           "jitter": dict(jitter=True), "mimicry": dict(mimicry=True), "combined": ALL_ON}
METRICS = ["pr_auc", "precision_at_k", "recall_at_k", "r_precision"]


def ledger(seed, **kw):
    tx, labels, _ = Gen(seed=seed, hard=True, **kw).build()
    F = account_features(tx, labels.account)
    return F, labels.set_index("account").loc[F.index, "mule"]


runs = []
for seed in SEEDS:
    t0 = time.time()
    F, y = ledger(seed)
    cols = OWN + [c for c in F.columns if c.startswith("nb_")]
    tr, te = train_test_split(F.index, test_size=0.4, stratify=y, random_state=seed)
    K = int(0.02 * len(te))
    base = detect.train(F.loc[tr], y[tr], cols, seed)
    # defence: augment training with an independently attacked ledger (different attack draws)
    Fa, ya = ledger(seed, attack_seed=1000, **ALL_ON)
    Xa = pd.concat([F.loc[tr, cols], Fa.loc[tr, cols]]); ya_ = pd.concat([y[tr], ya[tr]])
    aug = detect.HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, random_state=seed).fit(Xa, ya_)
    for name, kw in ATTACKS.items():
        Ft, yt = (F, y) if not kw else ledger(seed, **kw)
        for model, m in [("baseline", base), ("augmented", aug)]:
            s = m.predict_proba(Ft.loc[te, cols])[:, 1]
            runs.append(dict(seed=seed, attack=name, model=model, k=K, mules_in_test=int(yt[te].sum()),
                             **detect.evaluate(yt[te], s, K),
                             # recall@K is capped at K / #mules; R-precision (precision at K = #mules)
                             # is uncapped and shows ranking quality beyond the alert budget
                             r_precision=round(float(detect.precision_at_k(yt[te], s, int(yt[te].sum()))), 3)))
    print(f"seed {seed} done in {time.time() - t0:.0f}s", flush=True)

df = pd.DataFrame(runs)
summary = {}
for model in ["baseline", "augmented"]:
    summary[model] = {}
    ref = df[(df.model == "baseline") & (df.attack == "none")].set_index("seed")
    for name in ATTACKS:
        d = df[(df.model == model) & (df.attack == name)].set_index("seed")
        row = {}
        for mt in METRICS:
            rel = (d[mt] - ref[mt]) / ref[mt]  # drop vs the clean baseline detector, per seed
            row[mt] = dict(mean=round(d[mt].mean(), 3), std=round(d[mt].std(ddof=0), 3))
            row[mt + "_rel_change"] = dict(mean=round(rel.mean(), 3), std=round(rel.std(ddof=0), 3))
        summary[model][name] = row

out = dict(description="Hard-mode synthetic data; GBM with own + 1-hop neighbour features. Trained on clean "
                       "ledger; evaluated on the same test accounts of ledgers with attacks applied only to "
                       "laundering patterns. K = 2% of test accounts. rel_change is relative to the baseline "
                       "model on the clean ledger (negative = drop). recall_at_k is capped at K/#mules (~0.15) and extra hops add mules, so its drop there is mostly the larger denominator; r_precision = precision at K=#test mules. 'augmented' = training set also includes "
                       "train-account rows from an independently drawn all-attacks ledger.",
           seeds=SEEDS, summary=summary, runs=runs)
Path("results").mkdir(exist_ok=True)
Path("results/adversarial.json").write_text(json.dumps(out, indent=2))

# ---- figure ----
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
Path("results/fig").mkdir(parents=True, exist_ok=True)
names = list(ATTACKS); labels = ["No attack", "Structuring", "Extra hops", "Timing jitter", "Mimicry", "All combined"]
fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), sharey=True)
x = np.arange(len(names)); w = 0.38
for ax, mt, title in [(axes[0], "pr_auc", "PR-AUC"), (axes[1], "r_precision", "R-precision (top-N, N = number of test mules)")]:
    for j, (model, col, lab) in enumerate([("baseline", "#4c72b0", "Trained on clean data"),
                                           ("augmented", "#dd8452", "+ attack-augmented training")]):
        mu = [summary[model][n][mt]["mean"] for n in names]; sd = [summary[model][n][mt]["std"] for n in names]
        b = ax.bar(x + (j - .5) * w, mu, w, yerr=sd, capsize=3, color=col, label=lab)
        ax.bar_label(b, fmt="%.2f", fontsize=7, padding=2)
    ax.set_xticks(x); ax.set_xticklabels(labels, rotation=20, ha="right", fontsize=9)
    ax.set_title(title, fontsize=10); ax.set_ylim(0, 1.1); ax.grid(axis="y", alpha=.3)
    ax.spines[["top", "right"]].set_visible(False)
axes[0].legend(fontsize=8, loc="lower left")
fig.suptitle(f"Detector under adversarial laundering (hard mode, mean ± std over {len(SEEDS)} seeds)", fontsize=11)
fig.tight_layout(); fig.savefig("results/fig/adversarial.png", dpi=180)
print(json.dumps(summary, indent=1))
