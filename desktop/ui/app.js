// ClipperLocal app shell: sidebar, router, engine boot, live refresh.
import { $, API, ICON, api, esc, guard, keepDrafts, post, setAccent, state } from "./core.js";
import * as W from "./pages_work.js";
import * as L from "./pages_live.js";
import * as G from "./pages_grow.js";
import * as S from "./pages_setup.js";
import * as C from "./pages_check.js";
import * as K from "./pages_campaigns.js";
import * as F from "./pages_find.js";

const PAGES = {
  find: F.find, agent: W.agent, crew: W.crew, review: W.review, pipeline: W.pipeline, clips: W.clips,
  browser: L.browser, phone: L.phone, autopilot: L.autopilot, report: L.report,
  trends: G.trends, money: G.money,
  campaigns: K.campaigns, setup: C.setup, channels: S.channels, formats: S.formats, models: S.models, brain: S.brain, settings: S.settings,
};
const NAV = [
  ["Work", [["agent", "Agent", ICON.agent], ["campaigns", "Campaigns", ICON.campaigns], ["find", "Find videos", ICON.find], ["crew", "Production crew", ICON.crew], ["pipeline", "Pipeline", ICON.pipeline], ["clips", "Clips", ICON.clips],
    ["browser", "Browser", ICON.browser], ["phone", "Phone", ICON.phone], ["autopilot", "Autopilot", ICON.autopilot]]],
  ["Grow", [["report", "Daily report", ICON.report], ["trends", "Trends", ICON.trends], ["money", "Monetization", ICON.money]]],
  ["Setup", [["setup", "Setup check", ICON.setup], ["channels", "Channels", ICON.channels], ["formats", "Formats", ICON.formats], ["models", "AI models", ICON.models],
    ["brain", "Brain", ICON.brain], ["settings", "Settings", ICON.settings]]],
];

function renderNav(current) {
  const s = state.status || {};
  const su = (state.status || {}).setup || {};
  const extra = { campaigns: `<span class="badge">${(s.campaigns || {}).new || ""}</span>`, setup: `<span class="badge" style="${su.required_fail ? "background:var(--bad)" : su.total_fail ? "background:var(--warn)" : ""}">${su.total_fail || ""}</span>`, clips: `<span class="badge">${s.review_count || ""}</span>`, browser: `<span class="note">${(s.channels || []).length || ""}</span>`,
    autopilot: `<span class="note" style="color:${s.autopilot?.paused ? "var(--bad)" : s.autopilot?.enabled ? "var(--ok)" : ""}">${s.autopilot?.paused ? "paused" : s.autopilot?.enabled ? "on" : "off"}</span>` };
  $("#nav").innerHTML = NAV.map(([lbl, items]) => `<div class="navlbl">${lbl}</div>` + items.map(([id, name, icon]) =>
    `<a class="nav" href="#/${id}" ${id === current || (current === "review" && id === "crew") ? 'aria-current="page"' : ""}>${icon}${name}${extra[id] || ""}</a>`).join("")).join("");
}

function renderSys() {
  const s = state.status || {};
  const nb = s.italy_box || {};
  const line = (ok, text) => `<a href="#/setup" class="sysline"><span class="dot" style="background:${ok ? "var(--ok)" : "var(--bad)"}"></span>${esc(text)}</a>`;
  const su = s.setup || {};
  const n = su.total_fail || 0;
  const flag = su.pending ? "" : n
    ? `<a href="#/setup" class="flag ${su.required_fail ? "bad" : "warn"}"><b>⚑ ${n} thing${n === 1 ? "" : "s"} need${n === 1 ? "s" : ""} setup</b><span>Click to see what's missing and fix it</span></a>`
    : `<a href="#/setup" class="flag ok"><b>✓ Everything is set up</b></a>`;
  $("#sys").innerHTML = flag + line(s.ollama, `AI · ${s.model || ""}`) + (s.twitch ? line(true, "Twitch key saved") : "") + line(nb.ok, nb.ok ? `Italy box · ${nb.city || "online"}` : "Italy box offline")
    + line(s.ffmpeg, "ffmpeg") + `<div style="border:1px solid var(--line3);border-radius:6px;padding:3px 8px;align-self:flex-start;color:var(--paper)">${s.monetization_mode ? "Monetization · 61–90s" : "Campaign mode · 20–60s"}</div>`;
}

let updateHtml = "";
function renderUpdate() {
  const u = (state.status || {}).update || {};
  const v = esc(u.latest || "");
  const btn = (label) => `<button class="btn sm paper" data-update>${label}</button>`;
  const html = !u.available ? ""
    : u.state === "running" || u.state === "pending" ? `<span>Downloading version ${v}${u.pct ? ` · ${u.pct}%` : ""}. The app will close and reopen by itself.</span>`
    : u.state === "done" ? `<span>Installing version ${v}. The app is about to close and reopen.</span>`
    : u.state === "failed" ? `<span>The update didn't work: ${esc(u.message)}</span>${btn("Try again")}`
    : `<span>New version ${v} is out.</span>${btn("Update and restart")}`;
  if (html === updateHtml) return;  // don't replace the button while it's being clicked
  updateHtml = html;
  $("#updbar").innerHTML = html;
  $("#updbar").classList.toggle("hidden", !html);
  document.body.classList.toggle("has-upd", !!html);
}

async function startUpdate(e) {
  if (!e.target.closest("[data-update]")) return;
  if (!confirm("The app will close, update and reopen. Anything the Agent or crew is doing will stop. Update now?")) return;
  await guard(() => post("/api/update"));
  await loadStatus();
}

function route() {
  const id = (location.hash.replace(/^#\/?/, "").split("?")[0]) || "agent";
  const page = PAGES[id] || PAGES.agent;
  state.page = page;
  renderNav(id);
  const main = $("#main");
  const fresh = main.cloneNode(false); main.replaceWith(fresh);   // drop old page listeners
  page.render(fresh);
  page.bind?.(fresh);
  keepDrafts(fresh);
}

async function loadStatus() {
  state.status = await api("/api/status");
  setAccent(state.status.accent);
  renderUpdate();
  renderSys();
  renderNav((location.hash.replace(/^#\/?/, "").split("?")[0]) || "agent");
}

async function boot() {
  const t0 = Date.now();
  for (;;) {
    try {
      if (API) {  // built-in copy inside the exe: switch to the live screens served by the engine
        const r = await fetch(`${API}/api/health`, { cache: "no-store" });
        if (r.ok) { location.replace(`${API}/`); return; }
      } else { await loadStatus(); break; }
    } catch {}
    $("#bootMsg").innerHTML = (Date.now() - t0) / 1000 < 40 ? "Starting the engine…"
      : "The engine isn't starting.<br>Run the ClipperLocal installer again (it repairs things). Details: <code>data/engine.log</code>.";
    await new Promise((r) => setTimeout(r, 700));
  }
  $("#boot").classList.add("hidden");
  window.addEventListener("hashchange", route);
  $("#updbar").addEventListener("click", startUpdate);
  route();
  setInterval(async () => {
    try { await loadStatus(); } catch { return; }
    // first run: if something required is missing, open the Setup check once instead of an Agent that can't answer
    const su = state.status.setup || {};
    if (!state.setupShown && !su.pending) {
      state.setupShown = true;
      if (su.required_fail && !location.hash) location.hash = "#/setup";
    }
    const p = state.page, el = $("#main");
    if (p && p.refresh && !document.hidden) Promise.resolve().then(() => p.refresh(el)).catch(() => {});
  }, 3500);
}
boot();
