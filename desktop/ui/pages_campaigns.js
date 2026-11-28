// Campaigns: what the Agent found with its own browser, and where each one stands. You apply; the Agent explains
// the next steps and the crew clips. The same cards also appear in the Agent chat. (Backend: app/opps.py)
import { $, $$, TAURI, api, esc, guard, header, invoke, post, toast } from "./core.js";

const STATUS = { found: "New", interested: "Interested", applied: "Applied", active: "Accepted · clipping", submitted: "Clips submitted",
  paid: "Paid", rejected: "Not accepted", expired: "Expired", dismissed: "Dismissed" };
const CONF = { high: ["ok", "Pay verified on the page"], medium: ["warn", "Partly verified"], low: ["", "Not verified"] };
const ACTIONS = {
  found: [["interested", "I'm interested", "pri"], ["applied", "I applied"], ["dismissed", "Not for me"]],
  interested: [["applied", "I applied", "pri"], ["dismissed", "Not for me"]],
  applied: [["active", "I was accepted", "pri"], ["rejected", "Not accepted"], ["study", "Read the rules again"]],
  active: [["submitted", "I submitted clips", "pri"], ["study", "Read the rules again"]],
  submitted: [["paid", "I got paid", "pri"]],
};

const openPage = (url) => (TAURI ? guard(() => invoke("open_external", { url })) : window.open(url, "_blank", "noopener"));

export function oppCard(o) {
  const [cc, ct] = CONF[o.confidence] || CONF.low;
  const info = o.info || {}, pb = o.playbook || {};
  const list = (xs) => (xs && xs.length ? `<ol class="small mut" style="margin:4px 0 0;padding-left:20px">${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>` : "");
  const acts = (ACTIONS[o.status] || []).map(([a, label, cls]) =>
    a === "paid"
      ? `<input data-amt="${o.id}" type="number" min="0" step="0.01" placeholder="Amount (optional)" style="width:150px"><button class="btn sm ${cls || ""}" data-opp-act="${a}" data-id="${o.id}">${label}</button>`
      : `<button class="btn sm ${cls || ""}" data-opp-act="${a}" data-id="${o.id}">${label}</button>`).join("");
  const subs = o.submissions || [];
  const todo = subs.filter((x) => x.status === "to_submit");
  const links = subs.length ? `<div class="col" style="gap:6px"><b class="small">Posted clips${todo.length ? ` · ${todo.length} to submit` : ""}</b>${subs.slice(0, 6).map((x) => `<div class="row small" style="gap:8px;flex-wrap:wrap">
      <span class="mono mut">#${x.clip_id}</span><span class="sub">${esc(x.channel)}</span>
      ${x.link ? `<a class="mut" href="${esc(x.link)}" target="_blank" rel="noopener" style="overflow:hidden;text-overflow:ellipsis;max-width:260px;white-space:nowrap">${esc(x.link)}</a><button class="btn sm" data-sub-copy="${esc(x.link)}">Copy link</button>`
        : `<input data-sub-link="${x.id}" placeholder="Paste the post's link" style="width:220px;height:26px">`}
      ${x.status === "to_submit" ? `<button class="btn sm pri" data-sub-done="${x.id}">I submitted this</button>` : `<span class="pill ok">submitted</span>`}</div>`).join("")}</div>` : "";
  const detail = `
    ${info.how_to_apply && info.how_to_apply.length ? `<b class="small">How to apply</b>${list(info.how_to_apply)}` : ""}
    ${pb.summary ? `<b class="small">How it works</b><div class="small mut">${esc(pb.summary)}</div>` : ""}
    ${pb.how_to_submit && pb.how_to_submit.length ? `<b class="small">How to submit your clips</b>${list(pb.how_to_submit)}` : ""}
    ${pb.how_paid && pb.how_paid.length ? `<b class="small">How you get paid</b>${list(pb.how_paid)}${pb.payout_timing ? `<div class="small mut">${esc(pb.payout_timing)}</div>` : ""}` : ""}
    ${pb.open_questions && pb.open_questions.length ? `<b class="small warn-t">The pages don't say</b>${list(pb.open_questions)}` : ""}
    ${o.evidence.length ? `<b class="small">Quotes from the page</b>${o.evidence.map((q) => `<div class="small sub">“${esc(q)}”</div>`).join("")}` : ""}
    ${(info.unverified || []).map((n) => `<div class="small warn-t">${esc(n)}</div>`).join("")}`;
  return `<div class="card pad col" style="gap:10px" data-opp-card="${o.id}">
    <div class="row" style="gap:8px;align-items:flex-start">
      <div style="flex:1;min-width:0"><b style="font-weight:600">${esc(o.title || o.site)}</b><div class="tiny sub">${esc(o.site)}</div></div>
      <span class="pill ${["applied", "active", "submitted", "paid"].includes(o.status) ? "ok" : ""}">${esc(STATUS[o.status] || o.status)}</span>
      <span class="pill ${cc}" title="Every quote and number shown was checked against the page text">${ct}</span></div>
    <div class="small">${o.payout_text ? esc(o.payout_text) : `<span class="sub">Payout not stated on the page</span>`}</div>
    <div class="row" style="gap:6px">${o.platforms.map((p) => `<span class="pill">${esc(p)}</span>`).join("") || `<span class="tiny sub">platforms not stated</span>`}
      <label class="row tiny sub" style="gap:6px;margin-left:auto">Streamer to clip <input data-opp-streamer="${o.id}" value="${esc(o.streamer)}" placeholder="twitch name" style="width:140px;height:26px"></label></div>
    ${links}
    <details><summary class="small acc-t" style="cursor:pointer">Details</summary><div class="col" style="gap:8px;margin-top:8px">${detail || `<span class="small sub">No more details were found on the page.</span>`}</div></details>
    <div class="row" style="gap:8px;flex-wrap:wrap"><button class="btn sm" data-opp-open="${esc(o.url)}">Open the page</button>${acts}</div></div>`;
}

// Click handling shared by the Campaigns page and the Agent chat cards.
export function bindOpp(el, refresh) {
  el.addEventListener("click", async (e) => {
    const open = e.target.closest("[data-opp-open]");
    if (open) return openPage(open.dataset.oppOpen);
    const cp = e.target.closest("[data-sub-copy]");
    if (cp) { try { await navigator.clipboard.writeText(cp.dataset.subCopy); toast("Link copied"); } catch (err) { toast(cp.dataset.subCopy); } return; }
    const sd = e.target.closest("[data-sub-done]");
    if (sd) {
      const inp = $(`[data-sub-link="${sd.dataset.subDone}"]`, el);
      await guard(() => post(`/api/opps/submissions/${sd.dataset.subDone}`, { status: "submitted", link: inp ? inp.value : null }));
      toast("Marked as submitted"); refresh && refresh(); return;
    }
    const b = e.target.closest("[data-opp-act]");
    if (!b) return;
    const id = b.dataset.id, act = b.dataset.oppAct;
    b.disabled = true;
    if (act === "study") {
      await guard(() => post(`/api/opps/${id}/study`));
      toast("Reading the campaign's pages. The explanation will appear in the Agent chat.");
    } else {
      const amt = act === "paid" ? parseFloat($(`[data-amt="${id}"]`, el)?.value) : NaN;
      const r = await guard(() => post(`/api/opps/${id}/status`, { status: act, amount: Number.isFinite(amt) ? amt : null }));
      if (r) toast(act === "applied" ? "Noted. The Agent is reading the rules now." : "Saved");
    }
    b.disabled = false;
    refresh && refresh();
  });
  el.addEventListener("change", async (e) => {
    const i = e.target.closest("[data-opp-streamer]");
    if (i) { await guard(() => api(`/api/opps/${i.dataset.oppStreamer}`, { method: "PATCH", body: { streamer: i.value } })); toast("Streamer saved"); }
  });
}

export async function hydrateOpps(root) {
  for (const box of $$("[data-opp-ids]", root)) {
    const ids = box.dataset.oppIds;
    try {
      const r = await api(`/api/opps?ids=${ids}`);
      box.innerHTML = `<div class="col" style="gap:10px;margin:6px 0 6px 38px;max-width:640px">${r.items.map(oppCard).join("")}</div>`;
    } catch (e) { /* the card just stays empty */ }
  }
}

export const campaigns = {
  render(el) {
    el.innerHTML = header("Campaigns", "Found by the Agent with its own browser. You apply; the Agent explains the next steps and the crew clips.",
      `<button class="btn pri" data-scout>Find campaigns now</button>`) + `<div class="page"><div class="pagepad" data-body style="max-width:920px"></div></div>`;
    this.refresh(el, true);
  },
  async refresh(el, force) {
    const a = document.activeElement;
    if (!force && a && ["INPUT", "TEXTAREA"].includes(a.tagName) && el.contains(a)) return;
    const [r, s] = await Promise.all([api("/api/opps"), api("/api/settings")]);
    const sc = s.scout || {};
    const by = (st) => r.items.filter((o) => st.includes(o.status));
    const sect = (title, sub, items, empty) => `<section class="col" style="gap:8px"><div class="row" style="gap:8px"><b>${title}</b><span class="small sub">${sub}</span></div>${items.map(oppCard).join("") || `<div class="small sub card pad">${empty}</div>`}</section>`;
    const run = r.scout.state === "running";
    $("[data-scout]", el).disabled = run;
    $("[data-body]", el).innerHTML = `
      ${run ? `<section class="card pad col" style="gap:8px"><div class="row"><span class="spinner" style="width:14px;height:14px;border-width:2px;margin:0"></span><b>Searching the web…</b><span class="small sub" style="margin-left:auto">${r.scout.done} of ${r.scout.total} pages · ${r.scout.found} new</span></div>
        <div class="bar"><span style="width:${r.scout.total ? (100 * r.scout.done) / r.scout.total : 5}%"></span></div><div class="tiny sub" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.scout.current)}</div></section>` : ""}
      <details class="card pad" ${sc.sites ? "" : ""}><summary style="cursor:pointer;font-weight:600">Search settings</summary>
        <div class="col" style="gap:12px;margin-top:12px">
          <label class="row small" style="gap:8px"><input type="checkbox" data-sc="enabled" ${sc.enabled !== false ? "checked" : ""}> Search every day</label>
          <div class="row" style="gap:16px;align-items:flex-end"><label class="f">At (local time)<input data-sc="time" value="${esc(sc.time || "10:00")}" style="width:90px"></label>
            <label class="f" style="flex:1 1 200px">Look for<input data-sc="focus" value="${esc(sc.focus || "GTA 6")}"></label>
            <label class="f">Pages per search<input data-sc="max_pages" type="number" min="3" max="30" value="${sc.max_pages || 10}" style="width:90px"></label></div>
          <label class="f">Extra pages to check (one address per line, for example a campaign listing you know)<textarea data-sc="sites" rows="3" placeholder="https://whop.com/...">${esc(sc.sites || "")}</textarea></label>
          <div class="tiny sub">The Agent reads these pages and web search results. It never applies, logs in or buys anything. To let it see pages that need your login, open its tab in the Browser window ("research") and log in there yourself.</div></div></details>
      ${sect("New", "found by the Agent, waiting for you", by(["found", "interested"]), "Nothing new. Press “Find campaigns now”, or ask the Agent in the chat.")}
      ${sect("In progress", "you applied · the crew is clipping", by(["applied", "active", "submitted"]), "No campaign in progress yet. After you apply to one, tell the Agent (or press “I applied”).")}
      ${by(["paid", "rejected", "expired", "dismissed"]).length ? sect("Finished", "", by(["paid", "rejected", "expired", "dismissed"]), "") : ""}`;
  },
  bind(el) {
    bindOpp(el, () => this.refresh(el, true));
    el.addEventListener("click", async (e) => {
      if (e.target.closest("[data-scout]")) { if (await guard(() => post("/api/opps/scout", { focus: "" }))) { toast("Searching. This takes a few minutes; the results show here and in the Agent chat."); this.refresh(el, true); } }
    });
    el.addEventListener("change", async (e) => {
      const t = e.target.closest("[data-sc]"); if (!t) return;
      const v = t.type === "checkbox" ? t.checked : t.type === "number" ? +t.value : t.value;
      await guard(() => post("/api/settings", { section: "scout", key: t.dataset.sc, value: v }));
      toast("Saved");
    });
  },
};
