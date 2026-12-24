// Find videos: the streamers the crew may clip, what's new on their channels, and a box to paste a link.
import { $, $$, ICON, api, clearDrafts, esc, guard, header, num, openLink, post, state, toast } from "./core.js";

const WHAT = [["clips", "Clips"], ["live", "Live now"], ["vods", "Past streams"]];
const FROM = { file: "config.yaml", app: "", campaign: "campaign" };
// "90", "1:30" (h:mm) or "1:30:00" -> seconds; "" -> null; anything else -> NaN
const seconds = (t) => {
  t = t.trim(); if (!t) return null;
  if (!/^\d+(:\d{1,2}){0,2}$/.test(t)) return NaN;
  const p = t.split(":").map(Number);
  return p.length === 1 ? p[0] * 60 : p[0] * 3600 + p[1] * 60 + (p[2] || 0);
};
const busyText = (s) => ({ queued: "waiting", downloading: "downloading", transcribing: "transcribing", finding: "finding moments", rendering: "rendering" }[s] || s);

export const find = {
  what: "clips", who: "mine", items: [], notes: [], list: [],

  render(el) {
    el.innerHTML = header("Find videos", "Your streamers, their newest videos, and links you want clipped") +
      `<div class="page"><div class="pagepad" style="max-width:1100px">
        <section class="card pad col"><div class="row"><b class="grow">Your streamers</b><span class="small sub">The crew only clips people on this list. Add the ones whose campaign you joined.</span></div>
          <div data-list class="row"></div>
          <form class="row" data-add><label class="sr" for="st-name">Twitch name, or a Twitch, YouTube or Kick channel link</label><input id="st-name" data-draft="find:name" placeholder="Twitch name, or a YouTube / Kick channel link" style="flex:1 1 200px">
            <label class="sr" for="st-credit">Credit line</label><input id="st-credit" data-draft="find:credit" placeholder="Credit line for captions (optional)" style="flex:2 1 260px"><button class="btn pri">Add streamer</button></form></section>
        <section class="card pad col"><b>Paste a link</b>
          <form class="row" data-link><label class="sr" for="ln-url">Link</label><input id="ln-url" data-draft="find:url" placeholder="Twitch, YouTube or Kick link: a clip, past stream or live channel" style="flex:3 1 320px">
            <label class="sr" for="ln-who">Streamer</label><select id="ln-who" data-linkwho style="flex:1 1 160px"></select><button class="btn pri">Clip this</button></form>
          <div class="small sub">From a long stream the app takes the liveliest 30 minutes. To pick the part yourself, copy the link with its time (Share, then tick the time).</div>
          <div data-jobs class="col small"></div></section>
        <section class="card pad col"><div class="row"><b>Browse</b><div class="seg" role="tablist" data-what>${WHAT.map(([v, l]) => `<button role="tab" type="button" aria-selected="${v === this.what}" data-w="${v}">${l}</button>`).join("")}</div>
            <label class="sr" for="br-who">Whose videos</label><select id="br-who" data-who></select><button class="btn" data-search>Search</button></div>
          <div data-results class="col"></div></section></div></div>`;
    this.load(el).then(() => this.search(el));
  },

  async load(el) {
    this.list = await api("/api/streamers");
    $("[data-list]", el).innerHTML = this.list.map((s) => `<span class="pill row" style="gap:6px;font-size:12px" title="${esc(s.credit)}">${esc(s.name)}${FROM[s.origin] ? ` <span class="sub">(${FROM[s.origin]})</span>` : ""}
      ${s.origin === "app" ? `<button type="button" class="chip" style="height:18px;padding:0 6px" data-remove="${esc(s.name)}" aria-label="Remove ${esc(s.name)}">✕</button>` : ""}</span>`).join("")
      || `<span class="small warn-t">Nobody yet, so the crew has nothing to clip. Add your first streamer below.</span>`;
    const options = this.list.map((s) => `<option value="${esc(s.name)}">${esc(s.name)}</option>`).join("");
    const linkWho = $("[data-linkwho]", el), who = $("[data-who]", el), before = linkWho.value;
    linkWho.innerHTML = `<option value="">Streamer: read from the link</option>${options}`;
    linkWho.value = before;
    who.innerHTML = `<option value="mine">My streamers</option><option value="all">Everyone playing the game</option>${options}`;
    who.value = [...who.options].some((o) => o.value === this.who) ? this.who : "mine";
    await this.jobs(el);
  },

  async jobs(el) {
    const rows = (await api("/api/sources")).filter((s) => s.kind !== "file").slice(0, 6);
    const box = $("[data-jobs]", el); if (!box) return;
    box.innerHTML = rows.map((s) => {
      const active = !["done", "error"].includes(s.status);
      return `<div class="row" style="flex-wrap:nowrap"><span class="mono sub">#${s.id}</span><span style="flex:none">${esc(s.streamer)}</span>
        <span class="grow mut" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(s.message)}">${esc(s.title || s.url)}</span>
        <span class="${s.status === "error" ? "bad-t" : s.status === "done" ? "ok-t" : "acc-t"}" style="flex:0 1 46%" title="${esc(s.message)}">${esc(s.status === "error" || s.status === "done" ? s.message : busyText(s.status) + (s.message ? " · " + s.message : ""))}</span>
        ${active ? `<button type="button" class="btn sm" data-stopsrc="${s.id}">Stop</button>` : s.status === "error" ? `<button type="button" class="btn sm" data-retrysrc="${s.id}">Retry</button>` : `<a class="btn sm" href="#/clips" style="text-decoration:none">See clips</a>`}</div>`;
    }).join("");
  },

  async search(el) {
    const box = $("[data-results]", el); if (!box) return;
    const ticket = (this.ticket = (this.ticket || 0) + 1);
    box.innerHTML = `<div class="row small sub"><span class="spinner" style="width:14px;height:14px;border-width:2px;margin:0"></span>Searching… ${state.status?.twitch ? "" : "(up to half a minute)"}</div>`;
    const q = this.who === "mine" ? "?mine=true" : this.who === "all" ? "" : `?streamer=${encodeURIComponent(this.who)}`;
    let res;
    try { res = await api(`/api/discover/${this.what}${q}`); } catch (e) { res = { items: [], notes: [e.message], failed: true }; }
    if (ticket !== this.ticket || !box.isConnected) return;  // a newer search replaced this one
    this.items = res.items;
    const card = (v, i) => `<div class="card col" style="gap:6px;padding:10px;background:var(--panel)">
      ${v.thumb ? `<img src="${esc(v.thumb)}" alt="" loading="lazy" style="width:100%;aspect-ratio:16/9;object-fit:cover;border-radius:6px;background:var(--thumb)">` : ""}
      <b class="small" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(v.title)}">${esc(v.title || "(no title)")}</b>
      <div class="row small sub"><span>${esc(v.streamer)}</span><span style="margin-left:auto">${v.kind === "live" ? (v.viewers == null ? "live now" : `${num(v.viewers)} watching`) : v.kind === "clip" ? `${num(v.viewers)} views · ${Math.round(v.duration)}s` : esc(v.duration) + (v.created ? ` · ${new Date(v.created).toLocaleDateString(undefined, { day: "numeric", month: "short" })}` : "")}</span></div>
      ${v.listed && v.kind === "vod" ? `<div class="row small" style="gap:6px;flex-wrap:nowrap"><label class="sr" for="from-${i}">Start at (hours:minutes)</label><input id="from-${i}" data-from="${i}" placeholder="start h:mm" title="Empty = the app finds the liveliest part" style="width:84px;height:28px">
        <label class="sr" for="len-${i}">How much</label><select id="len-${i}" data-len="${i}" style="height:28px;padding:0 6px"><option value="15">15 min</option><option value="30" selected>30 min</option><option value="60">60 min</option></select></div>` : ""}
      <div class="row" style="gap:6px"><button type="button" class="btn sm" data-watch="${i}">Watch</button>
      ${v.listed ? `<button type="button" class="btn sm pri" data-clip="${i}">${ICON.file}${v.kind === "live" ? "Record 20 min and clip" : v.kind === "vod" ? "Clip it" : "Clip this"}</button>`
        : `<button type="button" class="btn sm" data-addfound="${esc(v.streamer)}">Add ${esc(v.streamer)} to my list</button>`}</div></div>`;
    box.innerHTML = res.notes.map((n) => `<div class="small ${res.failed ? "bad-t" : "warn-t"}">${esc(n)}</div>`).join("") +
      (res.items.length ? `<div style="display:grid;gap:12px;grid-template-columns:repeat(auto-fill,minmax(230px,1fr))">${res.items.map(card).join("")}</div>`
        : res.notes.length ? "" : `<div class="small sub">Nothing found.</div>`);
  },

  refresh(el) { return this.jobs(el); },

  async add(el, name, credit = "") {
    toast(`Looking up ${name}…`);
    const r = await guard(() => post("/api/streamers", { name, credit }));
    if (!r) return false;
    toast(`${r.name} added. The crew may clip them now.`);
    await this.load(el); await this.search(el);
    return true;
  },

  bind(el) {
    el.addEventListener("click", async (e) => {
      const t = e.target.closest("button"); if (!t) return;
      if (t.dataset.w) { this.what = t.dataset.w; $$("[data-w]", el).forEach((b) => b.setAttribute("aria-selected", b === t)); this.search(el); }
      if (t.dataset.search != null) this.search(el);
      if (t.dataset.addfound) await this.add(el, t.dataset.addfound);
      if (t.dataset.remove) { if (await guard(() => api(`/api/streamers/${encodeURIComponent(t.dataset.remove)}`, { method: "DELETE" }))) { await this.load(el); this.search(el); } }
      if (t.dataset.stopsrc) { await guard(() => post(`/api/sources/${t.dataset.stopsrc}/stop`)); await this.jobs(el); }
      if (t.dataset.retrysrc) { await guard(() => post(`/api/sources/${t.dataset.retrysrc}/retry`)); await this.jobs(el); }
      if (t.dataset.watch != null) openLink(this.items[+t.dataset.watch].url);
      if (t.dataset.clip != null) {
        const v = this.items[+t.dataset.clip], body = { url: v.url, kind: v.kind, streamer: v.streamer, title: v.title, duration: v.seconds || (v.kind === "clip" ? v.duration : null) };
        if (v.kind === "vod") {
          const start = seconds($(`[data-from="${t.dataset.clip}"]`, el).value);
          if (Number.isNaN(start)) return toast("Write the start as hours:minutes, for example 1:30");
          body.start = start;
          body.length = 60 * $(`[data-len="${t.dataset.clip}"]`, el).value;
        }
        t.disabled = true;
        const r = await guard(() => post("/api/sources", body));
        if (r) { toast(`Added${r.part ? `: ${r.part} of the stream` : ""}. It downloads and gets cut into clips; watch it above.`); await this.jobs(el); } else t.disabled = false;
      }
    });
    el.addEventListener("change", (e) => { if (e.target.matches("[data-who]")) { this.who = e.target.value; this.search(el); } });
    el.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (e.target.matches("[data-add]")) {
        const name = $("#st-name", el).value.trim(); if (!name) return toast("Type the streamer's name or paste the channel link first");
        if (await this.add(el, name, $("#st-credit", el).value.trim())) clearDrafts(e.target);
      }
      if (e.target.matches("[data-link]")) {
        const url = $("#ln-url", el).value.trim(); if (!url) return toast("Paste a link first");
        const btn = $("button", e.target);
        btn.disabled = true; btn.textContent = "Checking the link…";
        const r = await guard(() => post("/api/sources", { url, streamer: $("[data-linkwho]", el).value }));
        btn.disabled = false; btn.textContent = "Clip this";
        if (r) { clearDrafts(e.target); toast(`Added a ${r.kind} from ${r.streamer}${r.part ? `, ${r.part} of the stream` : ""}.`); await this.jobs(el); }
      }
    });
  },
};
