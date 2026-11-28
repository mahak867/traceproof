# TraceProof

**Explainable, evidence-verified AI for mule-network investigation and suspicious transaction reporting**

> Entry for the **GIFT FutureLab Grand Challenge 2026-27** (GIFT City · GIFT-IFI · IIT Gandhinagar)
> Track: Cybersecurity, fraud prevention and risk management
> Status: 🟢 **Proof of concept running** on synthetic data. Detection, explanation, evidence-constrained STR drafting and claim checking all work end to end.

---

## The problem

India lost an estimated **₹22,495 crore** to cyber fraud in 2025, mostly through investment scams. The stolen money is laundered through networks of **mule accounts**, and banks have reported **24.67 lakh** of them to authorities.

Detection has improved: tools such as RBI's MuleHunter.AI now flag suspicious accounts at scale. The bottleneck has moved to **investigation**. For every alert, an analyst must manually trace a multi-hop network and write a suspicious transaction report (STR) for FIU-IND, within PMLA deadlines. Meanwhile the money keeps moving, often abroad.

## What TraceProof does

```
Alert ──► [1] Detect ──► [2] Explain ──► [3] Draft with proof ──► [4] Govern ──► Filed STR
           Graph NN       Counterfactual    On-site LLM + claim       Analyst sign-off,
           (Multi-GNN)    subgraph          checker (every fact       audit log, kill switch,
                                            must cite evidence)       regulator replay
```

1. **Detect.** Accounts and transfers are modelled as a graph. A graph neural network, built on IBM's open-source [Multi-GNN](https://github.com/IBM/Multi-GNN), scores laundering patterns: fan-in, fan-out, rapid pass-through and cycles.
2. **Explain.** It isolates the transfers that drive each alert and gives a counterfactual, for example *"without these 3 transfers, risk drops from 0.91 to 0.12."*
3. **Draft with proof.** A language model running on the bank's own servers drafts the STR. It may only state facts that carry an evidence ID. A deterministic checker verifies every ID, amount and date, and rejects anything it cannot prove.
4. **Govern.** An analyst must approve every report. All outputs and decisions go to a hash-chained, tamper-evident audit log, and a kill switch can disable the AI instantly.

The design is aligned to RBI's FREE-AI principles and runs fully on-premise, so customer data never leaves the institution.

## What is distinctive

| | Detection tools (MuleHunter.AI, Signzy, Data Sutram) | GenAI report writers (overseas vendors) | **TraceProof** |
|---|---|---|---|
| Flags suspicious accounts | ✅ | ➖ | ✅ (works alongside existing detection) |
| Drafts the STR | ❌ | ✅ | ✅ |
| Every claim verified against evidence | ❌ | ❌ / unpublished | ✅ **measured unsupported-claim rate** |
| Counterfactual explanation | ❌ | ❌ | ✅ |
| Runs fully on-site | varies | mostly cloud | ✅ |
| Indian regulatory fit (FIU-IND, IFSCA, FREE-AI) | partial | ❌ | ✅ |

## Proof-of-concept results (Nov 2026)

Run it yourself (about 15 seconds per run, CPU only):

```bash
pip install -r requirements.txt
python scripts/run_experiment.py 1 hard   # seed, mode (easy|hard)
python scripts/summarize.py
```

**Data.** A synthetic ledger of 5,000 accounts and about 61,000 transactions, with 120 injected laundering cases: fan-in, fan-out, cycle, scatter-gather, and mule chains that exit abroad. **Hard mode** adds camouflage (holds of up to about a day) and 250 legitimate look-alike accounts that also forward money quickly. All figures are the mean of 3 seeds.

| Detection (40-alert budget, 2% of test accounts) | PR-AUC easy | PR-AUC hard | Precision of top-40 alerts, hard |
|---|---|---|---|
| Hand-written pass-through rule | 0.39 | 0.31 | 0.48 |
| Gradient boosting, own-account features | 0.94 | 0.91 | 1.00 |
| Gradient boosting, own + neighbour (graph) features | **0.98** | **0.93** | **1.00** |

| Investigation and report | Hard mode |
|---|---|
| Typology tag accuracy on true alerts | 0.78 |
| Alerts where removing ≤5 transfers flips the risk below 0.5 (counterfactual found) | 0.93 |
| Median CPU time from alert to checked STR draft | about 0.3 s |
| Clean claims wrongly rejected by the checker | 0 / ~340 |
| Injected errors caught (fake IDs, missing evidence, wrong amount, count, party or time, invented pattern) | 100% |

**Honest limitations.**
- The data is synthetic and easier than real banking data, so real-world accuracy will be lower.
- The checker catches 100% of *factual* errors because claims carry structured values. It does **not** judge *relevance*. In our example case it verified a true but weakly related overseas transfer. That is why analyst sign-off stays mandatory.
- The drafter in the table above is a template. LLM drafter results are below.

### LLM drafter results (Nov 2026)

We replaced the template with a small open-weights instruct model running locally on CPU (`traceproof/llm_draft.py`). The model sees the evidence pack and the ledger rows it cites, and must return JSON claims in the checker's schema. It also writes a 2-3 sentence free-text narrative. Settings: hard mode, seed 1, greedy decoding, top-ranked alerts.

```bash
pip install torch transformers
python scripts/llm_eval.py 20                                         # Qwen2.5-0.5B-Instruct -> results/llm_eval.json
python scripts/llm_eval.py 5 Qwen/Qwen2.5-1.5B-Instruct _qwen1.5b     # -> results/llm_eval_qwen1.5b.json
```

| | Qwen2.5-0.5B (20 alerts) | Qwen2.5-1.5B (5 alerts) |
|---|---|---|
| Structured claims generated (malformed JSON included) | 62 (6 malformed) | 20 (2 malformed) |
| Fully verified by the checker | 4 (6.5%) | 6 (30%) |
| Unsupported-claim rate **before** the checker | **93.5%** | **70%** |
| Unsupported-claim rate **after** the checker (only verified claims kept) | **0%** | **0%** |
| Main rejection reasons | evidence not involving the account (26), unknown claim type (13), wrong total (10) | wrong total (5), no evidence (3), counterfactual mismatch (2) |
| Free-text narrative: unsupported IDs, amounts or dates | 5 / 96 mentions (5.2%) | 8 / 27 mentions (29.6%) |
| Median CPU time per alert | 43 s | 110 s |

**What this shows.** Small local models produce mostly unsupported structured claims. They add up totals wrongly, cite the wrong transactions and invent schema fields. The checker removes all of these, so every claim that reaches the analyst is provable. It also means the LLM adds little factual content: most verified claims were typology claims. The free-text narrative cannot be checked this way and contains invented amounts, so it should not go into a report.

**Caveats.**
- These are small samples on synthetic data. The 1.5B result comes from only 5 alerts, because the shared CPU was slow.
- The checker verifies the `asserts` fields, not the sentence. With 0.5B, 2 of 8 numbers in the text of verified claims were unsupported (for example, a typology claim whose sentence talked about a "100%" reduction). The report should show text generated from the verified fields, not the model's own sentence.
- The narrative check is done with regular expressions. It only catches IDs, amounts and dates, not false wording such as calling a domestic transfer "cross-border".
- The 2% target is met only after the checker, and only because the checker throws most of the output away. A larger model or constrained decoding is needed to make LLM drafting useful.

![money trail](results/fig/case_graph.png)

## How we will measure it

| Metric | Target |
|---|---|
| Time to draft an STR | at least 5x faster than the manual baseline from practitioner interviews |
| Unsupported-claim rate in generated STRs | under 2% with the checker |
| Detection recall at a fixed alert budget | match or beat the published Multi-GNN baseline |
| Robustness to splitting funds into small amounts or adding hops | under 10% recall drop |

These are targets. Results will be published here as they are measured.

## Data

- **IBM AMLworld:** synthetic bank transactions with laundering labels.
- **Elliptic / Elliptic2:** real, labelled Bitcoin transaction data, used for crypto off-ramps.
- **STR-Bench India (planned):** an open benchmark of synthetic investigation cases with gold-standard STRs.

No real customer data is used or stored in this repository.

## Planned stack

Python · PyTorch Geometric · FastAPI · open-weights LLM on-site (Qwen / Llama via Ollama or vLLM) · React and Cytoscape.js · Docker Compose · optional post-quantum signatures via liboqs.

## Roadmap

- [x] End-to-end proof of concept on synthetic data (detect → explain → STR → check)
- [ ] Reproduce the Multi-GNN baseline on IBM AMLworld
- [ ] Add a cross-border exit pattern and Elliptic data
- [x] Explainer and counterfactual engine (v1)
- [x] Evidence-constrained STR generator (template) and claim checker
- [x] Replace the template with an on-premise LLM and measure its unsupported-claim rate (first small-model results)
- [ ] Analyst dashboard and regulator replay view
- [ ] Hash-chained audit log and kill switch
- [ ] STR-Bench India v1 release
- [ ] Practitioner validation interviews
- [ ] IFSCA FinTech sandbox application and bank pilot

## Team

| Name | Role | Institution |
|---|---|---|
| **Mahak Fahad** (Team Lead) | Backend + AI/ML | Chennai Institute of Technology, B.E. CSE (2029) |
| **Roshini R** | Frontend + Design / UI-UX | Chennai Institute of Technology, B.E. CSE (2029) |

## License

To be decided. Apache-2.0 is planned, to stay compatible with the reused open-source components.
