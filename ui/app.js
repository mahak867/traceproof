"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const inr = (x) => "Rs " + Number(x).toLocaleString("en-IN", { maximumFractionDigits: 0 });
let cur = null, cy = null, kill = false, freezeTimer = null;

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(j.detail || r.statusText), { status: r.status });
  return j;
}
function toast(m) { const t = $("#toast"); t.textContent = m; t.classList.add("show"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 2600); }
const riskColor = (r) => (r >= 0.5 ? "var(--bad)" : "var(--ok)");

async function refreshStatus() {
  const s = await api("/api/status");
  kill = s.kill_switch;
  $("#aiBadge").textContent = kill ? "AI drafting OFF" : "AI drafting ON";
  $("#aiBadge").className = "badge " + (kill ? "bad" : "ok");
  $("#killBtn").textContent = kill ? "Re-enable AI" : "Kill switch";
  $("#dataset").textContent = `Synthetic: ${s.accounts.toLocaleString()} accounts, ${s.transactions.toLocaleString()} txns`;
  const v = await api("/api/audit/verify");
  $("#chainBadge").textContent = v.valid ? `chain valid · ${v.length}` : `CHAIN BROKEN @${v.bad_index}`;
  $("#chainBadge").className = "badge " + (v.valid ? "ok" : "bad");
}

async function loadAlerts() {
  const a = await api("/api/alerts");
  $("#qcount").textContent = a.length;
  $("#alerts").innerHTML = a.map((x) => `<li data-acc="${x.account}" class="${cur === x.account ? "sel" : ""}">
    <span class="acc">${x.account}</span><span class="r" style="color:${riskColor(x.risk)}">${x.risk.toFixed(2)}</span>
    <span class="st ${x.status}">${x.status === "new" ? "new alert" : x.status}${x.typologies ? " · " + x.typologies.join(", ").replaceAll("_", " ") : ""}</span></li>`).join("");
  document.querySelectorAll("#alerts li").forEach((li) => (li.onclick = () => openCase(li.dataset.acc)));
  const sel = $("#replayCase"), v = sel.value;
  sel.innerHTML = `<option value="">All events</option>` + a.map((x) => `<option>${x.account}</option>`).join("");
  sel.value = v;
  return a;
}

async function openCase(acc) {
  cur = acc;
  document.querySelectorAll("#alerts li").forEach((li) => li.classList.toggle("sel", li.dataset.acc === acc));
  const c = await api(`/api/cases/${acc}`);
  renderCase(c);
  await loadStr();
  loadAlerts(); refreshStatus();
}

function renderCase(c) {
  $("#cAcc").textContent = c.account;
  $("#cRisk").textContent = c.risk.toFixed(2);
  $("#cRisk").style.color = riskColor(c.risk);
  setRiskNow(c.removed.length ? c.current_risk : null);
  $("#cTags").innerHTML = c.typologies.length ? c.typologies.map((t) => `<span class="tag ${t === "cross_border_exit" ? "xb" : ""}">${t.replaceAll("_", " ")}</span>`).join("") : '<span class="muted">none tagged</span>';
  const cf = c.counterfactual;
  $("#cfLine").innerHTML = cf.removed.length
    ? `<b>Counterfactual:</b> without <b>${cf.removed.length}</b> transfer(s) (red), risk drops from <b>${cf.base.toFixed(2)}</b> to <b style="color:${riskColor(cf.after)}">${cf.after.toFixed(2)}</b>.`
    : "No counterfactual found within 5 transfers.";
  renderFreeze(c.freeze);
  renderGraph(c.graph);
}

function setRiskNow(r) {
  const el = $("#cRiskNow");
  if (r === null || r === undefined) { el.textContent = ""; return; }
  el.innerHTML = `&rarr; <span style="color:${riskColor(r)}">${r.toFixed(2)}</span> <span class="xs muted">after removals</span>`;
}

function renderFreeze(f) {
  clearInterval(freezeTimer);
  if (!f) { $("#cFreeze").textContent = "-"; $("#cFreezeSub").textContent = ""; return; }
  const tick = () => {
    const h = f.hours_since_first_inflow_at_alert + (Date.now() / 1000 - f.opened_at_epoch) / 3600;
    const hh = Math.floor(h), mm = Math.floor((h - hh) * 60), ss = Math.floor(((h - hh) * 60 - mm) * 60);
    $("#cFreeze").textContent = `T+${hh}h ${String(mm).padStart(2, "0")}m ${String(ss).padStart(2, "0")}s`;
  };
  tick(); freezeTimer = setInterval(tick, 1000);
  $("#cFreezeSub").textContent = `since first inflow · in ${inr(f.inflow_total)}` + (f.exited_abroad ? ` · ${inr(f.exited_abroad)} already abroad` : "");
}

function renderGraph(g) {
  const els = [
    ...g.nodes.map((n) => ({ data: { id: n.id, label: n.id, alert: n.alert ? 1 : 0, fx: n.foreign ? 1 : 0 } })),
    ...g.edges.map((e) => ({ data: { ...e, label: inr(e.amount), w: Math.max(1.2, Math.min(7, Math.log10(e.amount + 1) - 2.5)) },
      classes: [e.counterfactual ? "cf" : "", e.exit ? "exit" : "", e.removed ? "gone" : "", e.own ? "own" : ""].join(" ") })),
  ];
  if (cy) cy.destroy();
  cy = cytoscape({
    container: $("#cy"), elements: els, wheelSensitivity: 0.25, minZoom: 0.2, maxZoom: 3,
    style: [
      { selector: "node", style: { "background-color": "#8aa0b8", width: 14, height: 14, label: "data(label)", "font-size": 7, color: "#4a5868", "text-valign": "bottom", "text-margin-y": 3 } },
      { selector: "node[fx = 1]", style: { "background-color": "#7c3aed", shape: "diamond", width: 18, height: 18 } },
      { selector: "node[alert = 1]", style: { "background-color": "#d97706", width: 30, height: 30, "border-width": 4, "border-color": "#fde68a", "font-size": 11, "font-weight": 700, color: "#16202c", "z-index": 10 } },
      { selector: "edge", style: { width: "data(w)", "line-color": "#c3ccd7", "target-arrow-color": "#c3ccd7", "target-arrow-shape": "triangle", "curve-style": "bezier", "arrow-scale": 0.8, opacity: 0.8 } },
      { selector: "edge.own", style: { "line-color": "#7d8ea3", "target-arrow-color": "#7d8ea3", opacity: 1 } },
      { selector: "edge.exit", style: { "line-color": "#7c3aed", "target-arrow-color": "#7c3aed", "line-style": "solid", opacity: 1 } },
      { selector: "edge.cf", style: { "line-color": "#dc2626", "target-arrow-color": "#dc2626", opacity: 1, "z-index": 9, label: "data(label)", "font-size": 8, color: "#b42318", "text-background-color": "#fff", "text-background-opacity": 0.85, "text-background-padding": 1 } },
      { selector: "edge.gone", style: { "line-style": "dashed", opacity: 0.35, "line-color": "#999", "target-arrow-color": "#999", label: "removed" } },
      { selector: "edge:selected", style: { "overlay-opacity": 0.15, "overlay-color": "#1f4e8c" } },
    ],
    layout: { name: "cose", animate: false, nodeRepulsion: 6000, idealEdgeLength: 55, randomize: false, componentSpacing: 60, padding: 20 },
  });
  cy.on("tap", "edge", async (ev) => {
    const d = ev.target.data();
    const restore = ev.target.hasClass("gone");
    try {
      const r = await api(`/api/cases/${cur}/remove`, { method: "POST", body: { txn_id: d.id, restore } });
      ev.target.toggleClass("gone", !restore);
      setRiskNow(r.removed.length ? r.risk_after : null);
      toast(`${restore ? "Restored" : "Removed"} ${d.id} (${inr(d.amount)}): risk ${r.risk_before.toFixed(2)} -> ${r.risk_after.toFixed(2)}`);
      refreshStatus();
    } catch (e) { toast(e.message); }
  });
  cy.on("mouseover", "edge", (ev) => { const d = ev.target.data(); $("#cy").title = `${d.id}: ${d.source} -> ${d.target}, ${inr(d.amount)}, ${d.channel}, ${d.ts}`; });
}

async function loadStr() {
  let s;
  try { s = await api(`/api/cases/${cur}/str`); }
  catch (e) {
    $("#claims").innerHTML = `<div class="killed">${esc(e.message)}<div class="xs muted" style="margin-top:6px">The analyst can still investigate the graph manually.</div></div>`;
    $("#strMeta").textContent = ""; setButtons("open", false); $("#caseStatus").textContent = "Filing is paused while AI drafting is disabled."; return;
  }
  $("#strMeta").textContent = `${s.claims.filter((c) => c.verified).length}/${s.claims.length} verified`;
  $("#claims").innerHTML = s.claims.map((c) => claimHtml(c, s.status)).join("");
  document.querySelectorAll(".claim .txt").forEach((el) => {
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); el.blur(); } });
    el.addEventListener("blur", () => editClaim(el));
  });
  setButtons(s.status, s.all_verified);
}

function claimHtml(c, status) {
  const editable = status === "open" ? 'contenteditable="true" spellcheck="false"' : "";
  return `<div class="claim ${c.verified ? "" : "bad"}" data-idx="${c.idx}">
    <div class="txt" ${editable} data-orig="${esc(c.text)}">${esc(c.text)}</div>
    <div class="meta"><span class="verdict">${c.verified ? "&#10003; verified" : "&#10007; rejected: " + esc(c.verdict)}${c.edited ? " (edited)" : ""}</span>
    <span class="ev" title="${esc(c.evidence.join(", "))}">${c.evidence.length} evidence: ${esc(c.evidence.slice(0, 3).join(", "))}${c.evidence.length > 3 ? "..." : ""}</span></div></div>`;
}

async function editClaim(el) {
  const text = el.textContent.trim();
  if (text === el.dataset.orig) return;
  const idx = el.closest(".claim").dataset.idx;
  try {
    const r = await api(`/api/cases/${cur}/claims/${idx}`, { method: "POST", body: { text } });
    toast(r.verified ? "Edit verified against the ledger" : "Edit rejected: " + r.verdict);
    await loadStr(); refreshStatus();
  } catch (e) { toast(e.message); }
}

function setButtons(status, allOk) {
  const open = status === "open";
  $("#approveBtn").disabled = !open || !allOk;
  $("#rejectBtn").disabled = !open;
  $("#caseStatus").innerHTML = open
    ? allOk ? "All claims verified. Analyst sign-off required to file." : '<span style="color:var(--bad)">Fix or reject the red claims before approval.</span>'
    : `Case <b class="st ${status}">${status}</b>. Recorded in the audit chain.`;
}

async function decide(decision) {
  let reason = "";
  if (decision === "reject") { reason = prompt("Reason for rejecting this draft?", "Insufficient link to predicate offence"); if (!reason) return; }
  try { await api(`/api/cases/${cur}/decision`, { method: "POST", body: { decision, reason } }); toast(`Case ${decision}d`); await loadStr(); loadAlerts(); refreshStatus(); }
  catch (e) { toast(e.message); }
}

async function toggleKill() {
  const enabled = !kill;
  await api("/api/kill-switch", { method: "POST", body: { enabled, reason: enabled ? "Analyst halted AI drafting" : "Re-enabled after review" } });
  await refreshStatus(); toast(enabled ? "Kill switch ON: AI drafting disabled" : "AI drafting re-enabled");
  if (cur) loadStr();
}

function fmtData(e) {
  const d = e.data || {};
  switch (e.event) {
    case "alert_opened": return `risk ${d.risk} · ${(d.typologies || []).join(", ")} · ${d.model}`;
    case "str_drafted": return `${d.claims} claims · ${d.drafter} · ${d.evidence_ids?.length} evidence IDs`;
    case "claim_checked": return d.verdicts.map((v) => `#${v.idx} ${v.verified ? "ok" : v.verdict}`).join(", ");
    case "claim_edited": return `#${d.idx} "${esc(d.after)}" &rarr; <b style="color:${d.verified ? "var(--ok)" : "var(--bad)"}">${esc(d.verdict)}</b>`;
    case "txn_removed": return `${d.restore ? "restored" : "removed"} ${d.txn_id} · risk ${d.risk_before} &rarr; ${d.risk_after}`;
    case "analyst_approved": return `filed with ${d.claims.length} verified claims`;
    case "analyst_rejected": return esc(d.reason);
    case "kill_switch": return `${d.enabled ? "AI DISABLED" : "AI re-enabled"} · ${esc(d.reason)}`;
    default: return esc(JSON.stringify(d));
  }
}

async function loadReplay() {
  const acc = $("#replayCase").value;
  let rows, chain;
  if (acc) {
    const r = await api(`/api/cases/${acc}/replay`); rows = r.events; chain = r.chain;
    $("#recheck").innerHTML = r.recheck ? `<div class="xs muted" style="margin-bottom:4px">Final claims re-verified against the ledger now:</div>` +
      r.recheck.map((c) => `<div class="claim ${c.now === "verified" ? "" : "bad"}">${esc(c.text)} <b class="verdict">[${esc(c.now)}]</b></div>`).join("") : "";
  } else {
    const r = await api("/api/audit"); rows = r.entries; chain = r.verify; $("#recheck").innerHTML = "";
  }
  $("#chainBig").textContent = chain.valid ? `✓ Chain valid (${chain.length} entries)` : `✗ Chain broken at #${chain.bad_index}`;
  $("#chainBig").className = "badge big " + (chain.valid ? "ok" : "bad");
  const cls = { analyst_approved: "ev-approved", analyst_rejected: "ev-rejected", kill_switch: "ev-kill" };
  $("#chainRows").innerHTML = rows.map((e) => `<tr><td>${e.seq}</td><td class="mono xs">${e.ts.replace("T", " ").slice(0, 19)}</td>
    <td class="${cls[e.event] || ""}">${e.event}</td><td>${esc(e.actor)}</td><td class="mono xs">${e.case || "-"}</td>
    <td class="d">${fmtData(e)}</td><td class="h" title="${e.hash}">${e.prev_hash.slice(0, 8)} &rarr; ${e.hash.slice(0, 10)}</td></tr>`).join("") ||
    '<tr><td colspan="7" class="muted">No events yet.</td></tr>';
}

async function tamper() {
  const r = await api("/api/audit/tamper-demo?seq=1");
  $("#tamperOut").innerHTML = `Simulation on a copy: changing the actor of entry #${r.tampered_seq} to "intruder" gives
    <b style="color:var(--bad)">${r.verify.valid ? "valid" : "INVALID: " + esc(r.verify.reason) + " at #" + r.verify.bad_index}</b>.
    Real log: <b style="color:var(--ok)">${r.real_log.valid ? "still valid" : "invalid"}</b>.`;
}

document.querySelectorAll(".tab").forEach((b) => (b.onclick = () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === b.dataset.tab));
  if (b.dataset.tab === "replay") { if (cur && !$("#replayCase").value) $("#replayCase").value = cur; loadReplay(); }
  else if (cy) cy.resize();
}));
$("#replayCase").onchange = loadReplay;
$("#tamperBtn").onclick = tamper;
$("#approveBtn").onclick = () => decide("approve");
$("#rejectBtn").onclick = () => decide("reject");
$("#killBtn").onclick = toggleKill;

(async () => {
  $("#claims").innerHTML = '<div class="killed muted">Loading ledger and model...</div>';
  await refreshStatus();
  const a = await loadAlerts();
  const pick = new URLSearchParams(location.search).get("case") || a.find((x) => x.status === "new")?.account || a[0].account;
  openCase(pick);
})();
