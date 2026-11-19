const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let STATUS = { accounts: {} };

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || r.statusText);
  return j;
}
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.style.display = "block"; clearTimeout(t._h); t._h = setTimeout(() => (t.style.display = "none"), 4000); }

// ---------- tabs
document.querySelectorAll("nav button").forEach((b) => (b.onclick = () => {
  document.querySelectorAll("nav button, .tab").forEach((x) => x.classList.remove("active"));
  b.classList.add("active"); $("#" + b.dataset.tab).classList.add("active");
  refresh(true);
}));
const activeTab = () => document.querySelector("nav button.active").dataset.tab;

// ---------- health
async function loadStatus() {
  STATUS = await api("/api/status");
  const pill = (ok, label) => `<span class="${ok ? "ok" : "bad"}">${label}</span>`;
  $("#health").innerHTML =
    pill(STATUS.ffmpeg, "ffmpeg") + pill(STATUS.ollama, "AI " + (STATUS.model || "")) +
    pill(STATUS.twitch, "Twitch API") +
    `<span>${STATUS.monetization_mode ? "monetization mode (61-90s)" : "campaign mode"}</span>` +
    (STATUS.queue ? `<span>${STATUS.queue} queued</span>` : "") +
    (STATUS.config_file !== "config.yaml" ? pill(false, "no config.yaml") : "");
}

// ---------- find
async function discover(what) {
  $("#results").innerHTML = "<p class=hint>Loading…</p>";
  try {
    const user = $("#vodUser").value.trim();
    const items = await api(`/api/discover/${what}?streamer=${encodeURIComponent(user)}`);
    $("#results").innerHTML = items.length ? "" : "<p class=hint>Nothing found.</p>";
    items.forEach((it, i) => {
      const d = document.createElement("div");
      d.className = "res" + (it.listed ? "" : " unlisted");
      const extra = it.kind === "live"
        ? `<input type=number id=min${i} value=20 style="width:70px"> min `
        : it.kind === "vod" ? `from <input type=number id=fs${i} placeholder=0 style="width:60px"> to <input type=number id=fe${i} placeholder=60 style="width:60px"> min ` : "";
      d.innerHTML = `<img src="${esc(it.thumb)}" loading=lazy><div class=body>
        <b>${esc(it.streamer)}</b> · ${esc(it.kind)}<div class=meta>${esc(it.title)}<br>
        ${it.viewers != null ? it.viewers.toLocaleString() + " views" : ""} ${it.duration ? "· " + esc(it.duration) + (typeof it.duration === "number" ? "s" : "") : ""}</div>
        ${extra}<button ${it.listed ? "" : "disabled title='not in your streamers list'"}>${it.kind === "live" ? "Record" : "Process"}</button></div>`;
      d.querySelector("button").onclick = () => addSource({
        url: it.url, kind: it.kind, streamer: it.streamer, title: it.title,
        minutes: +($("#min" + i)?.value || 0) || null,
        start: $("#fs" + i)?.value ? $("#fs" + i).value * 60 : null,
        end: $("#fe" + i)?.value ? $("#fe" + i).value * 60 : null,
      });
      $("#results").appendChild(d);
    });
  } catch (e) { $("#results").innerHTML = `<p class=hint>⚠ ${esc(e.message)}</p>`; }
}
function addManual() {
  const n = (id) => ($(id).value === "" ? null : +$(id).value);
  addSource({ url: $("#mUrl").value.trim(), kind: $("#mKind").value, streamer: $("#mStreamer").value.trim(),
    start: n("#mStart") != null ? n("#mStart") * 60 : null, end: n("#mEnd") != null ? n("#mEnd") * 60 : null,
    minutes: n("#mMin") });
}
async function addSource(body) {
  try { await api("/api/sources", { method: "POST", body }); toast("Added — see the Processing tab"); loadStatus(); }
  catch (e) { toast("⚠ " + e.message); }
}

// ---------- queue
async function loadSources() {
  const rows = await api("/api/sources");
  $("#sources").innerHTML = "<tr><th>#</th><th>Streamer</th><th>Source</th><th>Status</th><th></th></tr>" +
    rows.map((s) => `<tr><td>${s.id}</td><td>${esc(s.streamer)}</td>
      <td>${esc(s.kind)} · <a href="${esc(s.url)}" target=_blank style="color:#8ab4ff">${esc((s.title || s.url).slice(0, 70))}</a></td>
      <td><span class="pill ${esc(s.status)}">${esc(s.status)}</span> ${esc(s.message)}</td>
      <td>${s.status === "error" ? `<button class=ghost onclick="retry(${s.id})">Retry</button>` : ""}</td></tr>`).join("");
}
async function retry(id) { await api(`/api/sources/${id}/retry`, { method: "POST" }); loadSources(); }

// ---------- review
function clipCard(c, posted = false) {
  const posts = Object.entries(c.posts || {}).map(([k, v]) =>
    `<div class="${v.ok ? "ok" : "bad"}">${esc(k)}: ${esc(v.msg)}</div>`).join("");
  const postBtns = Object.entries(STATUS.accounts || {}).flatMap(([p, names]) =>
    (names || []).map((n) => `<button class=ghost onclick="postClip(${c.id},'${esc(p)}','${esc(n)}')">→ ${esc(p)}:${esc(n)}</button>`)).join("");
  const v = c.video ? `<video src="${c.video}?v=${encodeURIComponent(c.render_path)}${c.status}" controls preload=metadata></video>`
                    : `<div class=hint>${c.status === "error" ? "⚠ failed" : "rendering…"}</div>`;
  return `<div class=clip id=clip${c.id}>
    <div class=top><span><input type=checkbox class=pick value=${c.id}> #${c.id} · ${esc(c.streamer || "compilation")} · ${c.is_compilation ? "compilation" : c.length + "s"}</span>
      <span class=score>★ ${(+c.score || 0).toFixed(1)}</span></div>
    ${v}
    <div class=reason>${esc(c.reason)}</div>
    <label>Hook (on-screen text)<input class=f-hook value="${esc(c.hook)}" style="width:100%"></label>
    <label>Title<input class=f-title value="${esc(c.title)}" style="width:100%"></label>
    <label>Caption<textarea class=f-desc rows=3>${esc(c.description)}</textarea></label>
    ${c.is_compilation ? "" : `<div class=row style="margin:0"><label>Start (s) <input class=f-start type=number step=0.5 value="${(+c.start).toFixed(1)}" style="width:80px"></label>
      <label>End (s) <input class=f-end type=number step=0.5 value="${(+c.end).toFixed(1)}" style="width:80px"></label></div>`}
    <div class=btns>
      <button class=ghost onclick="saveClip(${c.id})">Save (re-renders if hook/time changed)</button>
      ${posted ? "" : `<button onclick="setStatus(${c.id},'approved')">Approve</button>
      <button class=ghost onclick="setStatus(${c.id},'rejected')">Reject</button>`}
      <button class=ghost onclick="exportClip(${c.id})">Export file</button>
      ${c.video ? postBtns : ""}
    </div>
    <div class=posts>${posts}</div></div>`;
}
async function loadClips() {
  const picked = new Set([...document.querySelectorAll(".pick:checked")].map((x) => x.value));
  const clips = await api("/api/clips?status=" + $("#filter").value);
  $("#clips").innerHTML = clips.length ? clips.map((c) => clipCard(c)).join("") : "<p class=hint>No clips here yet.</p>";
  document.querySelectorAll(".pick").forEach((x) => (x.checked = picked.has(x.value)));
}
async function loadPosted() {
  const clips = await api("/api/clips?status=posted");
  $("#postedList").innerHTML = clips.length ? clips.map((c) => clipCard(c, true)).join("") : "<p class=hint>Nothing posted yet.</p>";
}
async function saveClip(id) {
  const el = $("#clip" + id), g = (s) => el.querySelector(s);
  const body = { hook: g(".f-hook").value, title: g(".f-title").value, description: g(".f-desc").value };
  if (g(".f-start")) { body.start = +g(".f-start").value; body.end = +g(".f-end").value; }
  const r = await api(`/api/clips/${id}`, { method: "PATCH", body });
  toast(r.rerender ? "Saved — re-rendering…" : "Saved");
}
async function setStatus(id, status) { await saveClip(id); await api(`/api/clips/${id}`, { method: "PATCH", body: { status } }); refresh(true); }
async function exportClip(id) { const r = await api(`/api/clips/${id}/export`, { method: "POST" }); toast("Saved to " + r.path); }
async function postClip(id, platform, account) {
  if (!confirm(`Post clip #${id} to ${platform}:${account}?`)) return;
  await saveClip(id);
  await api(`/api/clips/${id}/post`, { method: "POST", body: { platform, account } });
  toast("Uploading… result shows under the clip");
}
async function makeComp() {
  const ids = [...document.querySelectorAll(".pick:checked")].map((x) => +x.value);
  try { await api("/api/compilation", { method: "POST", body: { clip_ids: ids } }); toast("Building compilation…"); }
  catch (e) { toast("⚠ " + e.message); }
}

// ---------- refresh loop (doesn't clobber what you're typing or watching)
function busy() {
  const a = document.activeElement;
  if (a && a.closest && a.closest(".clips") && a.tagName !== "BUTTON") return true;
  return [...document.querySelectorAll("video")].some((v) => !v.paused);
}
async function refresh(force = false) {
  loadStatus().catch(() => {});
  const t = activeTab();
  if (t === "queue") loadSources();
  if (t === "review" && (force || !busy())) loadClips();
  if (t === "posted" && (force || !busy())) loadPosted();
}
refresh(true);
setInterval(refresh, 6000);
