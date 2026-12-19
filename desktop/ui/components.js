// Chat room used by the Agent and Production crew pages.
import { bindOpp, hydrateOpps } from "./pages_campaigns.js";
import { $, $$, API, ICON, api, av, clearDrafts, esc, guard, keepDrafts, md, post, saveDraft, toast } from "./core.js";

// thread: which saved chat to show (Agent page); leave out for rooms with a single chat.
export function chatRoom(el, room, { placeholder = "Message…", suggestions = [], onSent, thread } = {}) {
  el.innerHTML = `<div class="chatwrap">
      <div class="msgs"><div class="msgs-in" data-msgs></div></div>
      <div class="composer"><div class="composer-in">
        <div class="row" data-sugg style="margin-bottom:8px"></div>
        <form class="box" data-form><label class="sr" for="in-${room}">Message</label>
          <textarea id="in-${room}" data-draft="chat:${room}" rows="1" placeholder="${esc(placeholder)}"></textarea>
          <button class="sendbtn" data-go></button></form>
      </div></div></div>`;
  const box = $("[data-msgs]", el), input = $("textarea", el);
  const goBtn = $("[data-go]", el);
  const inThread = thread ? `&thread=${thread}` : "";
  let last = 0, working = false, sending = false, timer, loading = Promise.resolve();

  const renderRow = (r) => {
    const d = r.data || {};
    if (r.role === "user") return `<div class="m-user">${esc(r.content)}</div>`;
    if (r.role === "event") return `<div class="m-event">${esc(r.content)}</div>`;
    if (r.role === "tool") {
      let res = r.content; try { res = JSON.stringify(JSON.parse(r.content), null, 2); } catch {}
      const args = d.args ? Object.entries(d.args).map(([k, v]) => `${k}: ${JSON.stringify(v)}`).join(", ") : "";
      let html = `<div class="m-tool"><details><summary>✓ ${esc(r.author ? r.author + " · " : "")}${esc(d.name)}(${esc(args).slice(0, 110)})</summary><pre>${esc(res).slice(0, 5000)}</pre></details></div>`;
      if (r.action) html += actionCard(r.action);
      if (d.qr) html += `<div class="qr">${d.qr}<p>Scan with a phone on the same Wi-Fi</p></div>`;
      return html;
    }
    // assistant
    let html = "";
    if (r.content) html += `<div class="m-ag ${d.error ? "err" : ""}">${av(r.author || "Agent", 28)}<div class="body"><div class="who"><b style="color:var(--paper);font-weight:600">${esc(r.author || "Agent")}</b>${d.to_teammate ? " · to teammate" : ""}</div>${md(r.content)}</div></div>`;
    if (d.shortlist) html += shortlistCard(d.shortlist, r.id);
    if (d.opportunities) html += `<div data-opp-ids="${d.opportunities.join(",")}"></div>`;
    if (d.edited) html += `<div class="m-card"><div class="row"><b>#${d.edited} is edited</b><a class="btn sm pri" href="#/review" style="margin-left:auto;text-decoration:none">Review it</a></div></div>`;
    return html;
  };

  // one load at a time, so two of them can't add the same message twice
  function load(full = false) { return (loading = loading.catch(() => {}).then(() => refreshRoom(full))); }

  // one button: an arrow to send, a square to stop while the Agent or crew is working
  function goButton(on) {
    if (working === on && goBtn.innerHTML) return;
    working = on;
    goBtn.innerHTML = on ? ICON.stop : ICON.send;
    goBtn.type = on ? "button" : "submit";
    goBtn.classList.toggle("stopping", on);
    goBtn.setAttribute("aria-label", on ? "Stop" : "Send");
    goBtn.title = on ? "Stop (Esc)" : "Send (Enter)";
  }
  function showWorking(on) {
    goButton(on);
    $("[data-typing]", box)?.remove();
    if (on) box.insertAdjacentHTML("beforeend", `<div class="typing" data-typing>Working on it…</div>`);
  }

  async function refreshRoom(full) {
    const st = await api(`/api/chat/state?room=${room}`);  // asked first: when it says "done", the answer is already saved
    const rows = await api(`/api/chat?room=${room}&after=${full ? 0 : last}${inThread}`);
    if (full) { box.innerHTML = ""; last = 0; }
    const atBottom = el.querySelector(".msgs").scrollHeight - el.querySelector(".msgs").scrollTop - el.querySelector(".msgs").clientHeight < 120;
    $("[data-typing]", box)?.remove();
    for (const r of rows) {
      if (r.id <= last) continue;
      box.insertAdjacentHTML("beforeend", renderRow(r));
      last = r.id;
      if ((r.data || {}).opportunities) hydrateOpps(box);
    }
    showWorking(st.working || sending);
    if (rows.length || full) { const m = el.querySelector(".msgs"); if (atBottom || full) m.scrollTop = m.scrollHeight; }
    $("[data-sugg]", el).innerHTML = last ? "" : suggestions.map((s) => `<button class="chip" type="button">${esc(s)}</button>`).join("");
    $$("[data-sugg] .chip", el).forEach((b) => (b.onclick = () => send(b.textContent)));
  }
  async function send(text) {
    text = (text || "").trim(); if (!text) return;
    const typed = input.value.trim() === text;  // a suggestion chip leaves what you were typing alone
    if (typed) { clearDrafts(input); input.style.height = "auto"; }
    sending = true; showWorking(true);
    const sent = await guard(() => post("/api/chat", { room, text, thread: thread || 0 }));
    sending = false;
    if (!sent && typed && !input.value) { input.value = text; saveDraft(input); }
    await load();
    if (sent) onSent?.();
  }
  async function stop() {
    goBtn.disabled = true;
    const r = await guard(() => post(`/api/chat/stop?room=${room}`));
    goBtn.disabled = false;
    if (r) toast(r.stopped ? "Stopped. Type your correction." : "Nothing was running.");
    await load();
    input.focus();
  }
  goButton(false);
  goBtn.onclick = (e) => { if (working) { e.preventDefault(); stop(); } };
  $("[data-form]", el).onsubmit = (e) => { e.preventDefault(); send(input.value); };
  input.onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input.value); }
    if (e.key === "Escape" && working) { e.preventDefault(); stop(); }
  };
  input.oninput = () => { input.style.height = "auto"; input.style.height = Math.min(160, input.scrollHeight) + "px"; };

  bindOpp(el, () => hydrateOpps(el));
  el.addEventListener("click", async (e) => {
    const t = e.target.closest("button"); if (!t) return;
    if (t.dataset.confirm) { await guard(() => post(`/api/actions/${t.dataset.confirm}/confirm`)); toast("Publishing started"); load(true); }
    if (t.dataset.cancel) { await guard(() => post(`/api/actions/${t.dataset.cancel}/cancel`)); load(true); }
    if (t.dataset.edit) {
      const ids = $$(`[data-sl="${t.dataset.edit}"]:checked`, el).map((x) => +x.value);
      if (!ids.length) return toast("Tick at least one clip");
      await guard(() => post("/api/crew/edit", { clip_ids: ids })); toast("Editing started: two clips at a time"); load();
    }
  });

  keepDrafts(el);
  load(true);
  timer = setInterval(() => el.isConnected ? load().catch(() => {}) : clearInterval(timer), 1800);
  return { send, reload: () => load(true) };
}

function actionCard(a) {
  const done = a.status !== "pending";
  return `<div class="m-card"><div class="row"><b>Publish request #${a.id}</b><span class="pill ${done ? (a.status === "confirmed" ? "ok" : "") : "warn"}" style="margin-left:auto">${done ? esc(a.status) : "Needs your OK"}</span></div>
    <pre>${esc(a.summary)}</pre>
    ${done ? "" : `<div class="row"><button class="btn pri" data-confirm="${a.id}">Confirm &amp; publish</button><button class="btn" data-cancel="${a.id}">Cancel</button></div>`}</div>`;
}

function shortlistCard(ids, key) {
  return `<div class="m-card" data-shortlist="${key}"><div class="row"><b>Shortlist · pick what to edit</b><span class="pill warn" style="margin-left:auto">Waiting for you</span></div>
    <div class="col" data-sl-list="${key}">${ids.map((id) => `<label class="row" style="background:var(--panel);border-radius:8px;padding:8px"><input type="checkbox" checked data-sl="${key}" value="${id}"><span data-slc="${id}">Clip #${id}</span></label>`).join("")}</div>
    <div class="row"><button class="btn pri" data-edit="${key}">Start editing</button><a class="btn" href="#/clips" style="text-decoration:none">Look at them first</a></div></div>`;
}

async function waitForEngine(ms = 30000) {
  const end = Date.now() + ms;
  await new Promise((ok) => setTimeout(ok, 1500));
  while (Date.now() < end) {
    try { const r = await fetch(`${API}/api/health`, { cache: "no-store" }); if (r.ok) return true; } catch (e) {}
    await new Promise((ok) => setTimeout(ok, 700));
  }
  return false;
}

export async function restartEngine() {
  toast("Saving and restarting the engine to load the change…");
  const T = window.__TAURI__ && window.__TAURI__.core;
  try {
    if (T) await T.invoke("restart_engine");
    else await fetch(`${API}/api/restart`, { method: "POST" });
  } catch (e) {
    try { await fetch(`${API}/api/restart`, { method: "POST" }); } catch (e2) {}
  }
  const ok = await waitForEngine();
  if (ok) location.reload();
  else toast("The engine didn't come back. Close and reopen ClipperLocal; if it still fails, Undo the change.");
}
