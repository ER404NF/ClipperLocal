// Setup check page: what's ready, what's missing, and one-click fixes (backend: app/health.py).
import { $, $$, api, closeModal, esc, guard, header, modal, post, toast } from "./core.js";

const GROUPS = {
  required: ["Required", "The crew can't work without these."],
  recommended: ["Recommended", "Needed for phone control, finding streams and posting."],
  optional: ["Optional", ""],
};
const sizeText = (mb) => (!mb ? "" : mb >= 1000 ? `${(mb / 1000).toFixed(1).replace(/\.0$/, "")} GB` : `${mb} MB`);

export const setup = {
  data: null, hiddenJob: 0, open: new Set(), fast: null,

  render(el) {
    el.innerHTML = header("Setup check", "What's ready and what's missing. Anything missing can be fixed from here.",
      `<button class="btn" data-recheck>Check again</button>`) + `<div class="page"><div class="pagepad" data-body style="max-width:900px"><div class="row sub small" style="gap:10px"><span class="spinner" style="width:16px;height:16px;border-width:2px;margin:0"></span>Checking your setup…</div></div></div>`;
    this.load(el, true);
  },

  async load(el, fresh = false) {
    try { this.data = await api("/api/setup" + (fresh ? "?refresh=1" : "")); } catch (e) { return; }
    if (this.data.job.state === "running" && !this.fast) {
      this.fast = setInterval(() => (el.isConnected ? this.poll(el) : this.stopFast()), 1000);
    }
    this.draw(el);
  },

  stopFast() { clearInterval(this.fast); this.fast = null; },

  async poll(el) {
    try { this.data.job = await api("/api/setup/job"); } catch (e) { return; }
    if (this.data.job.state !== "running") { this.stopFast(); await this.load(el, true); return; }
    this.draw(el);
  },

  refresh(el) {
    const typing = $$("[data-in]", el).some((x) => x.value) || (document.activeElement && document.activeElement.tagName === "INPUT");
    if (typing && $("[data-body]", el)) return;  // don't wipe what's being typed
    return this.load(el);
  },

  draw(el) {
    const d = this.data, body = $("[data-body]", el);
    if (!d || !body) return;
    const bad = d.items.filter((i) => !i.ok), running = d.job.state === "running";
    const bulk = this.bulkList(d.items);
    const total = bulk.reduce((n, b) => n + (b.size_mb || 0), 0);
    const head = !bad.length
      ? `<section class="card pad row" style="gap:12px;border-color:#1D4A33"><span class="dot" style="background:var(--ok);width:12px;height:12px"></span><div><b>Everything is set up.</b><div class="small sub">ClipperLocal v${esc(d.version)}</div></div></section>`
      : `<section class="card pad col" style="gap:10px"><div class="row"><span class="dot" style="background:${d.summary.required_fail ? "var(--bad)" : "var(--warn)"};width:12px;height:12px"></span>
          <div><b>${bad.length} thing${bad.length === 1 ? "" : "s"} need${bad.length === 1 ? "s" : ""} attention</b>
          <div class="small sub">${d.summary.required_fail ? `${d.summary.required_fail} required: the crew can't work until ${d.summary.required_fail === 1 ? "it's" : "they're"} fixed.` : "Nothing blocks the crew, but some features won't work yet."}</div></div></div>
          ${bulk.length && !running ? `<div class="row"><button class="btn pri" data-fixall>Fix ${bulk.length} thing${bulk.length === 1 ? "" : "s"} automatically${total ? ` · about ${sizeText(total)} to download` : ""}</button><span class="small sub">You'll see exactly what happens and confirm first.</span></div>` : ""}</section>`;
    const jobHtml = d.job.state !== "idle" && d.job.started !== this.hiddenJob ? this.jobCard(d.job) : "";
    const groups = Object.entries(GROUPS).map(([g, [title, sub]]) => {
      const rows = d.items.filter((i) => i.group === g);
      if (!rows.length) return "";
      return `<section class="col" style="gap:8px"><div class="row" style="gap:8px"><b>${title}</b><span class="small sub">${sub}</span></div>${rows.map((i) => this.row(i, running)).join("")}</section>`;
    }).join("");
    body.innerHTML = head + jobHtml + groups;
  },

  // what "Fix everything" does: the automatic fixes (not the optional update, and not picking a model the user already has)
  bulkList(items) {
    return items.filter((i) => !i.ok && i.fix && i.group !== "optional" && (i.fix.kind === "auto" || (i.fix.kind === "model" && !i.fix.installed.length)))
      .map((i) => i.fix.kind === "model"
        ? { action: "model", arg: i.fix.recommended.name, label: i.label, what: i.fix.what, size_mb: i.fix.size_mb }
        : { action: i.fix.action, label: i.label, what: i.fix.what, size_mb: i.fix.size_mb, admin: i.fix.admin });
  },

  row(i, running) {
    const col = i.ok ? "var(--ok)" : i.group === "required" ? "var(--bad)" : "var(--warn)";
    const f = i.fix, open = this.open.has(i.id) || (!i.ok && f && f.kind === "model");
    let right = i.ok ? `<span class="pill ok">ready</span>` : "";
    if (!i.ok && f) {
      if (f.kind === "auto") right = `<button class="btn sm pri" data-fix="${esc(f.action)}" ${running ? "disabled" : ""}>Fix</button>`;
      else if (f.kind !== "model") right = `<button class="btn sm" data-toggle="${esc(i.id)}">${open ? "Hide" : f.kind === "input" ? "Enter it" : "How to fix"}</button>`;
    }
    let more = "";
    if (!i.ok && f && open) {
      const steps = f.steps ? `<ol class="small mut" style="margin:0;padding-left:20px;display:flex;flex-direction:column;gap:4px">${f.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>` : "";
      if (f.kind === "manual") {
        more = steps + `<div class="row">${f.page ? `<a class="btn sm" href="#/${esc(f.page)}">${esc(f.button || "Open")}</a>` : ""}<button class="btn sm" data-recheck>Check again</button></div>`;
      } else if (f.kind === "input") {
        more = steps + `<div class="row" style="align-items:flex-end">${f.fields.map((x) => `<label class="f" style="flex:1 1 200px">${esc(x.label)}<input data-in="${esc(x.key)}" type="${x.secret ? "password" : "text"}" placeholder="${esc(x.placeholder || "")}" autocomplete="off"></label>`).join("")}<button class="btn sm pri" data-save="${esc(f.action)}">${esc(f.button || "Save")}</button></div>`;
      } else if (f.kind === "model") {
        const use = f.installed.length
          ? `<div class="small mut">These models are already on this PC. Pick one to use (no download):</div>
             <div class="row"><select data-usemodel>${f.installed.map((m) => `<option value="${esc(m.name)}">${esc(m.name)} · ${m.size_gb} GB${m.caps.includes("vision") ? " · sees screenshots" : ""}</option>`).join("")}</select><button class="btn sm pri" data-usebtn>Use this model</button></div><div class="small sub">or</div>`
          : "";
        more = `${use}<div class="row"><button class="btn sm ${f.installed.length ? "" : "pri"}" data-fix="model" data-arg="${esc(f.recommended.name)}" ${running ? "disabled" : ""}>Download ${esc(f.recommended.name)} · about ${f.recommended.size_gb} GB</button></div>
          <div class="small sub">Want a bigger model? Download it with Ollama or on the AI models page, then press Check again.</div>`;
      }
    }
    const lines = i.ok ? esc(i.detail)
      : esc(i.problem) + (f && f.kind === "auto" ? `<div class="tiny sub">${esc(f.what)}${f.size_mb ? ` · about ${sizeText(f.size_mb)}` : ""}${f.admin ? " · Windows asks for permission" : ""}</div>` : "");
    return `<div class="card pad col" style="gap:10px" data-row="${esc(i.id)}"><div class="row" style="gap:12px;flex-wrap:nowrap;align-items:flex-start"><span class="dot" style="background:${col};margin-top:6px"></span>
      <div style="flex:1;min-width:0"><b style="font-weight:600">${esc(i.label)}</b><div class="small ${i.ok ? "sub" : "mut"}">${lines}</div></div>${right}</div>${more ? `<div class="col" style="gap:8px;padding-left:19px">${more}</div>` : ""}</div>`;
  },

  jobCard(j) {
    const icon = { pending: `<span class="sub">○</span>`, running: `<span class="spinner" style="width:14px;height:14px;border-width:2px;margin:0"></span>`, done: `<span class="ok-t">✓</span>`, failed: `<span class="bad-t">✕</span>` };
    const done = j.state === "done", failed = j.items.filter((x) => x.state === "failed");
    return `<section class="card pad col" style="gap:10px"><div class="row"><b>${done ? (failed.length ? `Finished: ${failed.length} didn't work` : "Finished") : "Working on it…"}</b>
        ${done ? `<button class="btn sm" data-closejob style="margin-left:auto">Close</button>` : `<span class="small sub" style="margin-left:auto">Keep ClipperLocal open. It continues where it stopped if the connection drops.</span>`}</div>
      ${j.items.map((x) => `<div class="col" style="gap:4px"><div class="row" style="gap:10px;flex-wrap:nowrap">${icon[x.state]}<span style="font-weight:500">${esc(x.label)}</span>
          ${x.state === "failed" ? `<button class="btn sm" data-retry="${esc(x.id)}" data-arg="${esc(x.arg || "")}" style="margin-left:auto">Try again</button>` : ""}</div>
        ${x.state === "running" && x.pct != null ? `<div class="bar"><span style="width:${x.pct}%"></span></div>` : ""}
        <div class="small ${x.state === "failed" ? "bad-t" : "sub"}" style="padding-left:24px">${esc(x.state === "failed" ? x.message : x.state === "running" ? (x.log[x.log.length - 1] || "starting…").trim() : x.state === "done" ? x.message : "waiting")}</div></div>`).join("")}</section>`;
  },

  confirm(list, el) {
    const total = list.reduce((n, b) => n + (b.size_mb || 0), 0), admin = list.some((b) => b.admin);
    modal(`<h3>Fix ${list.length === 1 ? "this" : "these"} now?</h3>
      <div class="col" style="gap:8px;margin:12px 0">${list.map((b) => `<div class="row small" style="gap:8px;flex-wrap:nowrap;align-items:flex-start"><span class="acc-t">•</span><span><b style="font-weight:600">${esc(b.label)}</b> · ${esc(b.what)}${b.size_mb ? ` <span class="sub">(about ${sizeText(b.size_mb)})</span>` : ""}</span></div>`).join("")}</div>
      <div class="small mut col" style="gap:4px">${total ? `<div>About ${sizeText(total)} will be downloaded. Keep the PC on and connected.</div>` : ""}${admin ? `<div>Windows will ask for permission once. Choose Yes.</div>` : ""}<div>If something fails you'll see why and what to do, and you can try again.</div></div>
      <div class="row" style="margin-top:14px"><button class="btn pri" data-go>Yes, proceed</button><button class="btn" data-no>Cancel</button></div>`);
    $("#modalBox").onclick = async (e) => {
      if (e.target.closest("[data-no]")) return closeModal();
      if (!e.target.closest("[data-go]")) return;
      closeModal();
      await this.run(el, list);
    };
  },

  async run(el, list) {
    const r = await guard(() => post("/api/setup/fix", { fixes: list.map((b) => ({ action: b.action, arg: b.arg })) }));
    if (r) { this.hiddenJob = 0; await this.load(el); }
  },

  bind(el) {
    el.addEventListener("click", async (e) => {
      const t = e.target.closest("button"); if (!t) return;
      const d = this.data;
      if (t.dataset.recheck != null) { toast("Checking…"); await this.load(el, true); }
      if (t.dataset.toggle) { this.open.has(t.dataset.toggle) ? this.open.delete(t.dataset.toggle) : this.open.add(t.dataset.toggle); this.draw(el); }
      if (t.dataset.fixall != null) this.confirm(this.bulkList(d.items), el);
      if (t.dataset.fix) {
        const item = d.items.find((i) => i.fix && (i.fix.action === t.dataset.fix || (t.dataset.fix === "model" && i.id === "model")));
        if (!item) return;
        const f = item.fix;
        this.confirm([{ action: t.dataset.fix, arg: t.dataset.arg || undefined, label: item.label, what: f.kind === "model" ? `Download ${t.dataset.arg}` : f.what, size_mb: f.size_mb, admin: f.admin }], el);
      }
      if (t.dataset.retry) await this.run(el, [{ action: t.dataset.retry, arg: t.dataset.arg || undefined }]);
      if (t.dataset.closejob != null) { this.hiddenJob = d.job.started; this.draw(el); }
      if (t.dataset.usebtn != null) {
        const name = $("[data-usemodel]", el).value;
        if (await guard(() => post("/api/settings", { section: "team", key: "model", value: name }))) { toast(`Using ${name}`); await this.load(el, true); }
      }
      if (t.dataset.save) {
        const row = t.closest("[data-row]"), values = {};
        $$("[data-in]", row).forEach((x) => (values[x.dataset.in] = x.value));
        t.disabled = true;
        const r = await guard(() => post(`/api/setup/input/${t.dataset.save}`, { values }));
        t.disabled = false;
        if (r) { toast(r.message || "Saved"); await this.load(el, true); }
      }
    });
  },
};
