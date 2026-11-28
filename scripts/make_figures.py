import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt, networkx as nx
from traceproof.synth import Gen
from traceproof import explain

Path("results/fig").mkdir(parents=True, exist_ok=True)
ex = json.load(open("results/example_case_hard_seed1.json"))["pack"]
tx, _, _ = Gen(seed=1, hard=True).build()
acc = ex["account"]
sub = explain.flow_subgraph(tx, acc)
# keep the money trail: transfers >= Rs 1 lakh within 2 hops of the account
big = sub[sub.amount >= 1e5]
hop1 = set(big.loc[big.src == acc, "dst"]) | set(big.loc[big.dst == acc, "src"]) | {acc}
sub = big[big.src.isin(hop1) | big.dst.isin(hop1)]
G = nx.DiGraph()
for r in sub.itertuples():
    G.add_edge(r.src, r.dst, amt=r.amount)
cf = set(ex["counterfactual"]["removed"])
ecol = ["#d62728" if any(t in cf for t in sub[(sub.src == u) & (sub.dst == v)].txn_id) else "#999" for u, v in G.edges]
ncol = ["#d62728" if n == acc else ("#ff7f0e" if n.startswith("FX") else "#1f77b4") for n in G.nodes]
plt.figure(figsize=(7, 4.2))
pos = nx.kamada_kawai_layout(G)
nx.draw_networkx(G, pos, node_color=ncol, edge_color=ecol, node_size=[500 if n == acc else 160 for n in G.nodes],
                 font_size=7, width=[2.5 if c == "#d62728" else 0.8 for c in ecol], arrowsize=8)
nx.draw_networkx_edge_labels(G, pos, edge_labels={(u, v): f"Rs {d['amt']/1e5:.1f}L" for u, v, d in G.edges(data=True)}, font_size=6)
plt.title(f"Money trail around flagged account {acc} (transfers >= Rs 1 lakh; red = transfers that drive the alert)", fontsize=8)
plt.axis("off"); plt.tight_layout(); plt.savefig("results/fig/case_graph.png", dpi=200)

rows = json.load(open("results/summary.json"))
get = lambda mode, m, k: float([r[3] for r in rows if r[:3] == [mode, m, k]][0].split()[0])
fig, ax = plt.subplots(figsize=(5, 2.6))
labels = ["Rule baseline", "Own features", "Own + neighbour\n(graph) features"]
ms = ["rules_baseline", "gbm_own_features", "gbm_graph_features"]
x = range(3); w = 0.38
ax.bar([i - w/2 for i in x], [get("easy", m, "pr_auc") for m in ms], w, label="Standard synthetic", color="#9ecae1")
ax.bar([i + w/2 for i in x], [get("hard", m, "pr_auc") for m in ms], w, label="Hard (camouflaged)", color="#08519c")
ax.set_xticks(list(x)); ax.set_xticklabels(labels, fontsize=7); ax.set_ylabel("PR-AUC", fontsize=8); ax.set_ylim(0, 1)
ax.legend(fontsize=7, loc="upper left"); ax.set_title("Mule-account detection (mean of 3 seeds)", fontsize=8)
plt.tight_layout(); plt.savefig("results/fig/detection.png", dpi=200)
print("ok")
