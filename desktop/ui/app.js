// GTA Clipper UI. Runs inside the Rust (Tauri) app, or in a normal browser as fallback.
const TAURI = window.__TAURI__ && window.__TAURI__.core;
const API = location.protocol.startsWith("http") && location.port === "8765" ? "" : "http://127.0.0.1:8765";
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let STATUS = { channels: [] };
let lastChatId = 0;
let sending = false;

async function api(path, opts = {}) {
  const r = await fetch(API + path, { headers: { "Content-Type": "application/json" }, ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || r.statusText);
  return j;
}
const invoke = (cmd, args) => (TAURI ? TAURI.invoke(cmd, args) : Promise.reject(new Error("desktop app only")));
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.style.display = "block"; clearTimeout(t._h); t._h = setTimeout(() => (t.style.display = "none"), 4500); }
function modal(html) { $("#modalBox").innerHTML = html; $("#modal").classList.remove("hidden"); }
function closeModal() { $("#modal").classList.add("hidden"); }
$("#modal").onclick = (e) => { if (e.target.id === "modal") closeModal(); };
const md = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>");

// open a channel's window (own login profile) or fall back to the normal browser
async function openAccount(key, url, title) {
  if (TAURI) {
    try { await invoke("open_account_browser", { key, title: title || key, url }); return; }
    catch (e) { toast("Couldn't open window: " + e); }
  }
  window.open(url, "_blank");
}
async function revealFile(path) {
  if (TAURI) { try { await invoke("reveal_file", { path }); return; } catch (e) { toast(String(e)); } }
  toast("File: " + path);
}

// ---------------------------------------------------------------- navigation
document.querySelectorAll(".nav").forEach((b) => (b.onclick = () => show(b.dataset.view)));
function show(view) {
  document.querySelectorAll(".nav").forEach((x) => x.classList.toggle("active", x.dataset.view === view));
  document.querySelectorAll(".view").forEach((x) => x.classList.toggle("active", x.id === view));
  refresh(true);
}
const current = () => $(".nav.active").dataset.view;

// ---------------------------------------------------------------- status
async function loadStatus() {
  STATUS = await api("/api/status");
  const p = (ok, t) => `<span class="${ok ? "ok" : "bad"}">${esc(t)}</span>`;
  $("#health").innerHTML = p(STATUS.ollama, "AI " + (STATUS.model || "")) + p(STATUS.ffmpeg, "ffmpeg") +
    p(STATUS.twitch, "Twitch API") + p(STATUS.config_file === "config.yaml", "config.yaml") +
    `<span class="ok">${STATUS.monetization_mode ? "Monetization mode" : "Campaign mode"}</span>`;
  $("#setMonet").checked = STATUS.monetization_mode;
  $("#setLayout").value = STATUS.layout;
}

// ---------------------------------------------------------------- chat
const SUGGEST = [
  "What can you do?",
  "What's live right now from my streamers?",
  "Find today's top GTA 6 clips from my streamers",
  "Show me clips waiting for review",
  "Make a top 5 compilation from the approved clips",
];
function renderSuggest() {
  $("#suggest").innerHTML = lastChatId ? "" : SUGGEST.map((s) => `<button type=button>${esc(s)}</button>`).join("");
  $("#suggest").querySelectorAll("button").forEach((b) => (b.onclick = () => sendChat(b.textContent)));
}
function toolLine(r) {
  const d = r.data || {};
  let res = r.content;
  try { res = JSON.stringify(JSON.parse(r.content), null, 2); } catch {}
  const args = d.args ? Object.entries(d.args).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(", ") : "";
  return `<div class=tool><details><summary>🔧 ${esc(d.name)}(${esc(args).slice(0, 120)})</summary><pre>${esc(res).slice(0, 6000)}</pre></details></div>`;
}
function actionCard(a) {
  const done = a.status !== "pending";
  return `<div class=action id=act${a.id}><b>Publish request #${a.id}</b><pre>${esc(a.summary)}</pre>
    ${done ? `<div class=hint>${a.status === "confirmed" ? "✅ Confirmed" : "✖ Cancelled"}</div>`
      : `<div class=btns><button onclick="confirmAction(${a.id})">Confirm & publish</button>
         <button class=ghost onclick="cancelAction(${a.id})">Cancel</button></div>`}</div>`;
}
function renderRow(r) {
  if (r.role === "user") return `<div class="msg user">${esc(r.content)}</div>`;
  if (r.role === "assistant") return r.content ? `<div class="msg assistant ${r.data && r.data.error ? "err" : ""}">${md(r.content)}</div>` : "";
  if (r.role === "event") return `<div class=event>${esc(r.content)}</div>`;
  if (r.role === "tool") {
    let html = toolLine(r);
    if (r.action) html += actionCard(r.action);
    if (r.data && r.data.qr) html += `<div class=qr>${r.data.qr}<p>Scan with your phone (same Wi-Fi) → download → open in Edits</p></div>`;
    return html;
  }
  return "";
}
async function loadChat(full = false) {
  const rows = await api("/api/chat?after=" + (full ? 0 : lastChatId));
  if (full) $("#messages").innerHTML = "";
  const box = $("#messages");
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  $("#typing")?.remove();
  for (const r of rows) {
    if (r.id <= lastChatId && !full) continue;
    box.insertAdjacentHTML("beforeend", renderRow(r));
    lastChatId = Math.max(lastChatId, r.id);
  }
  if (sending) box.insertAdjacentHTML("beforeend", `<div class=typing id=typing>Agent is working…</div>`);
  if (atBottom || full || rows.length) box.scrollTop = box.scrollHeight;
  renderSuggest();
}
async function sendChat(text) {
  text = (text || "").trim();
  if (!text || sending) return;
  sending = true; $("#sendBtn").disabled = true; $("#chatInput").value = "";
  $("#messages").insertAdjacentHTML("beforeend", `<div class="msg user">${esc(text)}</div><div class=typing id=typing>Agent is working…</div>`);
  $("#messages").scrollTop = $("#messages").scrollHeight; $("#suggest").innerHTML = "";
  const poll = setInterval(() => loadChat().catch(() => {}), 1500);
  try { await api("/api/chat", { method: "POST", body: { text } }); }
  catch (e) { toast("⚠ " + e.message); }
  clearInterval(poll); sending = false; $("#sendBtn").disabled = false;
  await loadChat(true); loadBoards();
}
$("#chatForm").onsubmit = (e) => { e.preventDefault(); sendChat($("#chatInput").value); };
$("#chatInput").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendChat($("#chatInput").value); } };

async function confirmAction(id) {
  try { const r = await api(`/api/actions/${id}/confirm`, { method: "POST" }); handleHandoffs(r); }
  catch (e) { toast("⚠ " + e.message); }
  loadChat(true);
}
async function cancelAction(id) { await api(`/api/actions/${id}/cancel`, { method: "POST" }); loadChat(true); }

// Browser channels: open the account's upload page + show the file, person finishes the post.
function handleHandoffs(r) {
  if (r.errors && r.errors.length) toast("⚠ " + r.errors.join(" | "));
  if (r.uploading_via_api && r.uploading_via_api.length) toast("Uploading: " + r.uploading_via_api.join(", "));
  const hs = r.handoffs || [];
  if (!hs.length) return;
  let i = 0;
  const step = () => {
    const h = hs[i];
    openAccount(h.key, h.url, h.title);
    modal(`<h3>Post #${h.clip_id} on ${esc(h.key)} (${i + 1}/${hs.length})</h3>
      <ol class=hint><li>The account's upload page is open in its own window.</li>
      <li>Drag the video in — <a href="#" id=showFile>show file</a> <code>${esc(h.file)}</code></li>
      <li>Paste the caption, post, then come back and click <b>Posted</b>.</li></ol>
      ${h.edits_tip ? `<p class=hint>Instagram tip: for the Edits reach boost, use <b>Send to phone</b> instead, add music in Edits and post from there.</p>` : ""}
      <textarea id=capText>${esc(h.caption)}</textarea>
      <div class=btns style="margin-top:10px"><button class=ghost id=copyCap>Copy caption</button>
      ${h.edits_tip ? `<button class=ghost id=toPhone>Send to phone</button>` : ""}
      <button id=didPost>Posted ✓</button><button class=ghost id=skipPost>Skip</button></div>`);
    $("#showFile").onclick = (e) => { e.preventDefault(); revealFile(h.file); };
    revealFile(h.file);
    $("#copyCap").onclick = () => { navigator.clipboard.writeText($("#capText").value); toast("Caption copied"); };
    if ($("#toPhone")) $("#toPhone").onclick = () => phoneQR(h.clip_id);
    const next = () => { i++; i < hs.length ? step() : closeModal(); loadBoards(); };
    $("#didPost").onclick = async () => {
      const link = prompt("Paste the post link (optional):") || "";
      await api(`/api/clips/${h.clip_id}/mark_posted`, { method: "POST", body: { key: h.key, link } }); next();
    };
    $("#skipPost").onclick = next;
  };
  step();
}

async function phoneQR(cid) {
  try {
    const r = await api(`/api/clips/${cid}/phone`, { method: "POST" });
    modal(`<h3>Send clip #${cid} to your phone</h3><div class=qr style="width:260px;margin:auto">${r.qr_svg}</div>
      <p class=hint>Phone must be on the same Wi-Fi. Link: <code>${esc(r.url)}</code> (valid ${r.expires_in_min} min).
      On the phone: download → save → open <b>Edits</b> → add music → share to Instagram.
      If it doesn't load, allow the app through your firewall (port 8766).</p>
      <button class=ghost onclick="closeModal()">Close</button>`);
  } catch (e) { toast("⚠ " + e.message); }
}

// ---------------------------------------------------------------- pipeline boards
const STAGES = [["finding", "1 · Finding"], ["clipping", "2 · Clipping"], ["editing", "3 · Editing"], ["publishing", "4 · Publishing"]];
function itemHtml(it) {
  const st = it.status === "ready" ? "needs review" : it.status;
  const posted = it.posts ? Object.entries(it.posts).filter(([, v]) => v.ok).map(([k]) => k).join(", ") : "";
  return `<div class=item data-type="${it.type}" data-id="${it.id}"><div class=t>${esc(it.label)}</div>
    ${it.detail ? `<div class=d>${esc(it.detail).slice(0, 110)}</div>` : ""}
    <div class="s ${esc(it.status)}">${esc(st)}${posted ? " → " + esc(posted) : ""}</div></div>`;
}
async function loadBoards() {
  const b = await api("/api/board");
  const review = (b.publishing || []).filter((i) => i.status === "ready").length;
  $("#reviewCount").textContent = review || "";
  $("#board").innerHTML = STAGES.map(([k, t]) =>
    `<div class=col><h4>${t}<b>${(b[k] || []).length}</b></h4>${(b[k] || []).map(itemHtml).join("") || "<div class=hint>empty</div>"}</div>`).join("");
  $("#miniBoard").innerHTML = `<div class=mini>` + STAGES.map(([k, t]) =>
    `<h4>${t}<span>${(b[k] || []).length}</span></h4>${(b[k] || []).slice(0, 5).map(itemHtml).join("")}`).join("") + `</div>`;
  document.querySelectorAll(".item[data-type=clip]").forEach((el) => (el.onclick = () => focusClip(+el.dataset.id)));
  document.querySelectorAll(".item[data-type=source]").forEach((el) => (el.onclick = async () => {
    if (el.querySelector(".s.error") && confirm("Retry this video?")) { await api(`/api/sources/${el.dataset.id}/retry`, { method: "POST" }); loadBoards(); }
  }));
}
async function focusClip(id) {
  $("#filter").value = ""; show("clips"); await loadClips(true);
  const el = $("#clip" + id); if (el) { el.scrollIntoView({ behavior: "smooth", block: "center" }); el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 2000); }
}

// ---------------------------------------------------------------- clips
function clipCard(c) {
  const posts = Object.entries(c.posts || {}).map(([k, v]) =>
    `<div class="${v.ok ? "ok" : v.handoff ? "wait" : "bad"}">${esc(k)}: ${esc(v.msg)}</div>`).join("");
  const chans = (STATUS.channels || []).map((ch) =>
    `<button class=ghost onclick="publishClip(${c.id},'${esc(ch.key)}')" title="${ch.method === "api" ? "posts automatically" : "opens upload page"}">→ ${esc(ch.key)}</button>`).join("");
  const video = c.video ? `<video src="${API}${c.video}?v=${encodeURIComponent(c.render_path + c.status)}" controls preload=metadata></video>`
    : `<div class=hint>${c.status === "error" ? "⚠ failed: " + esc(c.reason) : "rendering…"}</div>`;
  return `<div class=clip id=clip${c.id}>
    <div class=top><span><input type=checkbox class=pick value=${c.id}> #${c.id} · ${esc(c.streamer || "compilation")} · ${c.is_compilation ? "compilation" : c.length + "s"} · ${esc(c.status)}</span>
    <span class=score>★ ${(+c.score || 0).toFixed(1)}</span></div>
    ${video}
    <div class=reason>${esc(c.reason)}</div>
    <label>Hook (on-screen)<input type=text class=f-hook value="${esc(c.hook)}"></label>
    <label>Title<input type=text class=f-title value="${esc(c.title)}"></label>
    <label>Caption<textarea class=f-desc rows=3>${esc(c.description)}</textarea></label>
    ${c.is_compilation ? "" : `<div class=row style="margin:0"><label>Start (s)<input class=f-start type=number step=0.5 value="${(+c.start).toFixed(1)}" style="width:90px"></label>
      <label>End (s)<input class=f-end type=number step=0.5 value="${(+c.end).toFixed(1)}" style="width:90px"></label></div>`}
    <div class=btns>
      <button class=ghost onclick="saveClip(${c.id})">Save</button>
      <button onclick="setStatus(${c.id},'approved')">Approve</button>
      <button class=ghost onclick="setStatus(${c.id},'rejected')">Reject</button>
      ${c.video ? `<button class=ghost onclick="phoneQR(${c.id})">📱 Send to phone</button>
      <button class=ghost onclick="exportClip(${c.id})">Export</button>` : ""}
    </div>
    ${c.video && chans ? `<div class=btns>${chans}</div>` : c.video ? `<div class=hint>Connect channels to publish.</div>` : ""}
    <div class=posts>${posts}</div></div>`;
}
function busy() {
  const a = document.activeElement;
  if (a && a.closest && a.closest("#clipGrid") && a.tagName !== "BUTTON") return true;
  return [...document.querySelectorAll("#clipGrid video")].some((v) => !v.paused);
}
async function loadClips(force = false) {
  if (!force && busy()) return;
  const picked = new Set([...document.querySelectorAll(".pick:checked")].map((x) => x.value));
  const clips = await api("/api/clips?status=" + $("#filter").value);
  $("#clipGrid").innerHTML = clips.length ? clips.map(clipCard).join("") : "<p class=hint>No clips here yet. Ask the agent to find some.</p>";
  document.querySelectorAll(".pick").forEach((x) => (x.checked = picked.has(x.value)));
}
async function saveClip(id, quiet = false) {
  const el = $("#clip" + id), g = (s) => el.querySelector(s);
  const body = { hook: g(".f-hook").value, title: g(".f-title").value, description: g(".f-desc").value };
  if (g(".f-start")) { body.start = +g(".f-start").value; body.end = +g(".f-end").value; }
  const r = await api(`/api/clips/${id}`, { method: "PATCH", body });
  if (!quiet) toast(r.rerender ? "Saved — re-rendering…" : "Saved");
}
async function setStatus(id, status) { await saveClip(id, true); await api(`/api/clips/${id}`, { method: "PATCH", body: { status } }); loadClips(true); loadBoards(); }
async function exportClip(id) { const r = await api(`/api/clips/${id}/export`, { method: "POST" }); revealFile(r.path); }
async function publishClip(id, key) {
  const ch = STATUS.channels.find((c) => c.key === key);
  if (!confirm(`Publish clip #${id} to ${key}?` + (ch && ch.method === "api" ? " It will upload automatically." : ""))) return;
  await saveClip(id, true);
  try { handleHandoffs(await api(`/api/clips/${id}/publish`, { method: "POST", body: { channels: [key] } })); }
  catch (e) { toast("⚠ " + e.message); }
  setTimeout(() => loadClips(true), 1500);
}
$("#filter").onchange = () => loadClips(true);
$("#refreshClips").onclick = () => loadClips(true);
$("#compBtn").onclick = async () => {
  const ids = [...document.querySelectorAll(".pick:checked")].map((x) => +x.value);
  try { await api("/api/compilation", { method: "POST", body: { clip_ids: ids } }); toast("Building compilation…"); }
  catch (e) { toast("⚠ " + e.message); }
};

// ---------------------------------------------------------------- channels
const API_FIELDS = {
  youtube: [["client_secrets", "Client secrets JSON path", "secrets/youtube_client.json"], ["privacy", "Privacy", "public"]],
  instagram: [["ig_user_id", "IG user ID", ""], ["access_token", "Access token", ""], ["graph_url", "Graph URL", "https://graph.facebook.com/v21.0"]],
  tiktok: [["access_token", "Access token", ""], ["mode", "Mode (inbox|direct)", "inbox"], ["privacy_level", "Privacy (direct mode)", "SELF_ONLY"]],
};
function renderApiFields() {
  const api = $("#chMethod").value === "api";
  $("#apiFields").innerHTML = api ? API_FIELDS[$("#chPlatform").value].map(([k, l, d]) =>
    `<label>${esc(l)}<input data-k="${k}" value="${esc(d)}"></label>`).join("") : "";
}
$("#chPlatform").onchange = renderApiFields; $("#chMethod").onchange = renderApiFields;
$("#chAdd").onclick = async () => {
  const creds = {}; document.querySelectorAll("#apiFields input").forEach((i) => (creds[i.dataset.k] = i.value.trim()));
  const platform = $("#chPlatform").value, name = $("#chName").value.trim(), method = $("#chMethod").value;
  try {
    await api("/api/channels", { method: "POST", body: { platform, name, method, creds } });
    $("#chName").value = ""; await loadStatus(); loadChannels();
    if (method === "browser") { const ch = STATUS.channels.find((c) => c.key === `${platform}:${name}`); if (ch) openAccount(ch.key, ch.home_url, `${ch.key} - log in`); }
    toast(method === "browser" ? "Log in inside the window that opened. It remembers the login." : "Saved");
  } catch (e) { toast("⚠ " + e.message); }
};
async function loadChannels() {
  const list = await api("/api/channels");
  $("#chList").innerHTML = list.length ? list.map((c) => `<div class=chan>
    <span class=n>${esc(c.key)}</span>
    <span class=m>${c.method === "api" ? "Official API · posts automatically" : "Browser login · you finish posts"}${c.source === "config.yaml" ? " · from config.yaml" : ""}</span>
    <span class="badge ${c.ready ? "ok" : "bad"}">${c.ready ? "ready" : "missing keys"}</span>
    <button class=ghost onclick="openAccount('${esc(c.key)}','${esc(c.home_url)}','${esc(c.key)}')">Open window</button>
    ${TAURI ? `<button class=ghost onclick="invoke('open_external',{url:'${esc(c.home_url)}'})">System browser</button>` : ""}
    ${c.id ? `<button class=ghost onclick="delChannel(${c.id})">Remove</button>` : ""}</div>`).join("")
    : "<p class=hint>No channels yet.</p>";
}
async function delChannel(id) { if (confirm("Remove this channel? (its saved login stays on disk)")) { await api(`/api/channels/${id}`, { method: "DELETE" }); loadStatus(); loadChannels(); } }

// ---------------------------------------------------------------- settings
$("#setMonet").onchange = async (e) => { await api("/api/settings", { method: "POST", body: { section: "clipping", key: "monetization_mode", value: e.target.checked } }); loadStatus(); toast("Applies to videos processed from now on"); };
$("#setLayout").onchange = async (e) => { await api("/api/settings", { method: "POST", body: { section: "render", key: "layout", value: e.target.value } }); toast("Layout saved"); };
$("#restartEngine").onclick = async () => { try { await invoke("restart_engine"); toast("Restarting…"); setTimeout(boot, 1500); } catch (e) { toast(String(e)); } };
$("#openAssets").onclick = () => revealFile(STATUS.assets);
async function loadSettings() {
  let info = `Engine: ${API || location.origin}<br>Videos: <code>${esc(STATUS.assets)}</code>`;
  if (TAURI) { try { const i = await invoke("engine_info"); info += `<br>App folder: <code>${esc(i.root || "not found!")}</code>`; } catch {} }
  $("#engineInfo").innerHTML = info;
}

// ---------------------------------------------------------------- loop + boot
async function refresh(force = false) {
  loadStatus().catch(() => {});
  loadBoards().catch(() => {});
  const v = current();
  if (v === "clips") loadClips(force).catch(() => {});
  if (v === "channels" && force) loadChannels().catch(() => {});
  if (v === "settings" && force) loadSettings().catch(() => {});
  if (v === "agent" && !sending) loadChat().catch(() => {});
}
async function boot() {
  const started = Date.now();
  $("#boot").classList.remove("hidden");
  while (true) {
    try { await loadStatus(); break; } catch {}
    const s = (Date.now() - started) / 1000;
    $("#bootMsg").innerHTML = s < 25 ? "Starting engine…"
      : `The engine isn't starting.<br>Did you run the setup script? Check <code>data/engine.log</code> in the app folder.`;
    await new Promise((r) => setTimeout(r, 700));
  }
  $("#boot").classList.add("hidden");
  renderApiFields();
  await loadChat(true);
  refresh(true);
}
boot();
setInterval(refresh, 4000);
