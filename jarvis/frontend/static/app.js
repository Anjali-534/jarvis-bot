// Jarvis chat window. Talks only to the local Jarvis server (127.0.0.1) with this launch's token.
"use strict";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const TOKEN = params.get("t") || sessionStorage.getItem("jarvis-token") || "";
if (params.get("t")) {
  sessionStorage.setItem("jarvis-token", params.get("t"));
  history.replaceState(null, "", "/");  // the token stays out of the address bar
}

const STATES = {
  idle: "Ready", waiting: "Say “Hey Jarvis” or type", listening: "Listening…", thinking: "Thinking…",
  speaking: "Speaking…", sleeping: "Sleeping", "mic-off": "Mic muted", "mic-problem": "Mic problem",
};
const DOC_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5"/></svg>';
// where a message came from, if it wasn't typed here
const FROM = { voice: { icon: "\u{1F3A4}", mine: "said out loud", his: "voice" },
  telegram: { icon: "\u{1F4F1}", mine: "from your phone", his: "Telegram" } };
function fromLine(source, whose) {
  const from = FROM[source];
  return from ? `<div class="meta"><span class="from" aria-hidden="true">${from.icon}</span> ${from[whose]}</div>` : "";
}
const X_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>';
const TRASH_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>';

const ui = {
  settings: {}, pinned: [], sending: false, asking: false, turnBubbles: new Map(), lastHim: null, chatId: null,
};

// ------------------------------------------------------------------ talking to the server
async function api(method, path, body, headers = {}) {
  const init = { method, headers: { "X-Jarvis-Token": TOKEN, ...headers } };
  if (body !== undefined) {
    if (body instanceof Blob) init.body = body;
    else { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
  }
  const res = await fetch(path, init);
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty */ }
  if (!res.ok) {
    const err = new Error((data && data.error) || `Error ${res.status}`);
    err.status = res.status; err.data = data;
    throw err;
  }
  return data;
}

function toast(text, ms = 3800) {
  const el = $("toast");
  el.textContent = text; el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.hidden = true; }, ms);
}

function esc(text) {
  const div = document.createElement("div");
  div.textContent = text == null ? "" : String(text);
  return div.innerHTML;
}

function rawUrl(id) { return `/api/uploads/${id}/raw?t=${encodeURIComponent(TOKEN)}`; }

// ------------------------------------------------------------------ messages
function scrollDown() {
  const box = $("messages");
  requestAnimationFrame(() => { box.scrollTop = box.scrollHeight; });
}

function hideEmpty() { $("empty").hidden = true; }

function attachedHtml(files) {
  if (!files || !files.length) return "";
  return '<div class="attached">' + files.map((f) => f.kind === "image"
    ? `<img src="${rawUrl(esc(f.id))}" alt="${esc(f.name)}" loading="lazy">`
    : `<span class="doc-chip">${DOC_ICON}<span>${esc(f.name)}</span></span>`).join("") + "</div>";
}

function addMine(text, source, files) {
  hideEmpty();
  const el = document.createElement("div");
  el.className = "msg me";
  el.innerHTML = `<div class="col">${attachedHtml(files)}<div class="bubble">${esc(text)}</div>` +
    fromLine(source, "mine") + "</div>";
  $("messages").appendChild(el);
  ui.lastHim = null;
  scrollDown();
}

function addNote(text) {
  hideEmpty();
  const el = document.createElement("div");
  el.className = "note";
  el.setAttribute("role", "note");
  el.innerHTML = `<b>Tip</b> ${esc(text)}`;
  $("messages").appendChild(el);
  scrollDown();
}

function himBubble(turn, source) {
  if (turn != null && ui.turnBubbles.has(turn)) return ui.turnBubbles.get(turn);
  if (turn == null && ui.lastHim && ui.lastHim.dataset.open === "1") return ui.lastHim;
  hideEmpty();
  const el = document.createElement("div");
  el.className = "msg him";
  el.dataset.open = "1";
  el.innerHTML = '<div class="avatar" aria-hidden="true"><span class="eye"></span><span class="eye"></span></div>' +
    '<div class="col"><div class="bubble"></div>' + fromLine(source, "his") + "</div>";
  $("messages").appendChild(el);
  if (turn != null) ui.turnBubbles.set(turn, el);
  ui.lastHim = el;
  return el;
}

function addHis(text, turn, source, animate = true) {
  const el = himBubble(turn, source);
  const bubble = el.querySelector(".bubble");
  const span = document.createElement("span");
  if (animate) span.className = "sentence";
  span.textContent = (bubble.textContent ? " " : "") + text;
  bubble.appendChild(span);
  if (turn != null) el.classList.add("streaming");
  scrollDown();
}

function endTurn(turn) {
  const el = ui.turnBubbles.get(turn);
  if (el) { el.classList.remove("streaming"); el.dataset.open = "0"; ui.turnBubbles.delete(turn); }
  setTyping("");
}

function renderChat(chat) {
  const box = $("messages");
  box.querySelectorAll(".msg").forEach((m) => m.remove());
  ui.turnBubbles.clear(); ui.lastHim = null;
  ui.chatId = chat ? chat.id : null;
  $("chat-title").textContent = (chat && chat.title) || "New chat";
  const messages = (chat && chat.messages) || [];
  $("empty").hidden = messages.length > 0;
  for (const m of messages) {
    if (m.role === "user") addMine(m.text, m.source, m.files);
    else {
      const el = himBubble(null, m.source);
      addHis(m.text, null, m.source, false);
      el.dataset.open = "1";
    }
  }
  if (ui.lastHim) ui.lastHim.dataset.open = "0";
  scrollDown();
}

function setTyping(text) {
  $("typing").hidden = !text;
  $("typing-text").textContent = text || "";
}

// ------------------------------------------------------------------ live events (what he says, his state)
function setState(state) {
  const el = $("status");
  el.dataset.state = state;
  $("status-text").textContent = STATES[state] || "Ready";
  $("mic").classList.toggle("live", state === "listening");
  document.body.classList.toggle("speaking", state === "speaking");
  if (state === "thinking" && !$("typing-text").textContent) setTyping("Thinking…");
  if (state !== "thinking" && $("typing-text").textContent === "Thinking…") setTyping("");
}

function onEvent(event) {
  switch (event.type) {
    case "state": setState(event.value); break;
    case "user":
      if (event.answer || event.source in FROM) addMine(event.text, event.source, event.files);
      if (event.answer) { ui.asking = false; $("asking").hidden = true; }
      break;
    case "say":
      if (event.filler) { setTyping(event.text); break; }
      setTyping("");
      addHis(event.text, event.turn, event.source);
      break;
    case "turn_end": endTurn(event.turn); loadChats(); break;
    case "ask": ui.asking = true; $("asking").hidden = false; $("input").focus(); updateSend(); break;
    case "voice": showVoice(event.on); break;
    case "notice": addNote(event.text); break;
  }
}

function connect() {
  const source = new EventSource(`/api/events?t=${encodeURIComponent(TOKEN)}`);
  source.onmessage = (msg) => { try { onEvent(JSON.parse(msg.data)); } catch (_) { /* ignore */ } };
  source.onerror = () => setState("idle");
}

// ------------------------------------------------------------------ sending
function updateSend() {
  const hasText = $("input").value.trim().length > 0;
  const uploading = ui.pinned.some((f) => f.uploading);
  $("send").disabled = uploading || (!hasText && !ui.pinned.length) || (ui.sending && !ui.asking);
}

function growInput() {
  const input = $("input");
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 180) + "px";
}

async function send(text) {
  const files = ui.asking ? [] : ui.pinned.filter((f) => !f.uploading).map((f) => f.id);
  const shown = ui.asking ? [] : ui.pinned.filter((f) => !f.uploading);
  if (!text && !files.length) return;
  if (!ui.asking) addMine(text || (shown.every((f) => f.kind === "image") ? "What's in this picture?" : "Give me a short summary of this."), "web", shown);
  $("input").value = ""; growInput();
  ui.sending = !ui.asking; updateSend();
  try {
    await api("POST", "/api/chat", { text, files });
  } catch (err) {
    if (err.status === 409 && err.data && err.data.needs_consent) {
      removeLastMine();
      $("input").value = text; growInput();
      ui.sending = false; updateSend();
      const ok = await askConsent(err.data.needs_consent);
      if (ok) return send(text);
      return;
    }
    toast(err.message);
  } finally {
    ui.sending = false; updateSend();
  }
}

function removeLastMine() {
  const mine = $("messages").querySelectorAll(".msg.me");
  if (mine.length) mine[mine.length - 1].remove();
  if (!$("messages").querySelector(".msg")) $("empty").hidden = false;
}

// ------------------------------------------------------------------ files: pick, drop, paste
function pinHtml(f) {
  const ext = (f.name.split(".").pop() || "").slice(0, 4);
  const thumb = f.kind === "image" && f.id ? `<img src="${rawUrl(esc(f.id))}" alt="">` : `<span class="ext-box">${esc(ext)}</span>`;
  const sub = f.uploading ? "" : `${Math.max(1, Math.round(f.size / 1024))} KB${f.kind === "image" ? " · photo" : ""}`;
  return `${thumb}<span class="info"><span class="name">${esc(f.name)}</span><span class="sub">${sub}</span></span>` +
    `<button type="button" data-act="unpin" title="Remove from this message">${X_ICON}</button>` +
    (f.id ? `<button type="button" data-act="delete" title="Delete the file">${TRASH_ICON}</button>` : "");
}

function renderPins() {
  const tray = $("file-tray");
  tray.innerHTML = "";
  ui.pinned.forEach((f, i) => {
    const el = document.createElement("div");
    el.className = "pin" + (f.uploading ? " uploading" : "");
    el.innerHTML = pinHtml(f);
    el.dataset.index = i;
    tray.appendChild(el);
  });
  updateSend();
}

$("file-tray").addEventListener("click", async (e) => {
  const button = e.target.closest("button");
  if (!button) return;
  const index = Number(button.closest(".pin").dataset.index);
  const file = ui.pinned[index];
  ui.pinned.splice(index, 1);
  renderPins();
  if (button.dataset.act === "delete" && file && file.id) {
    try { await api("DELETE", `/api/uploads/${file.id}`); toast(`Deleted ${file.name}`); refreshUploads(); }
    catch (err) { toast(err.message); }
  }
});

async function upload(file) {
  const pending = { name: file.name || "pasted-image.png", kind: (file.type || "").startsWith("image/") ? "image" : "document", size: file.size, uploading: true };
  ui.pinned.push(pending); renderPins();
  try {
    const meta = await api("POST", "/api/upload", file, { "X-File-Name": encodeURIComponent(pending.name), "Content-Type": "application/octet-stream" });
    Object.assign(pending, meta, { uploading: false });
  } catch (err) {
    ui.pinned.splice(ui.pinned.indexOf(pending), 1);
    toast(err.message, 5000);
  }
  renderPins(); refreshUploads();
}

function uploadAll(files) {
  for (const f of files) upload(f);
  $("input").focus();
}

$("attach").addEventListener("click", () => $("file-input").click());
$("file-input").addEventListener("change", (e) => { uploadAll([...e.target.files]); e.target.value = ""; });

let dragDepth = 0;
window.addEventListener("dragenter", (e) => {
  if (![...(e.dataTransfer?.types || [])].includes("Files")) return;
  e.preventDefault(); dragDepth++; $("drop").hidden = false;
});
window.addEventListener("dragover", (e) => { if ([...(e.dataTransfer?.types || [])].includes("Files")) e.preventDefault(); });
window.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $("drop").hidden = true; });
window.addEventListener("drop", (e) => {
  e.preventDefault(); dragDepth = 0; $("drop").hidden = true;
  if (e.dataTransfer?.files?.length) uploadAll([...e.dataTransfer.files]);
});
window.addEventListener("paste", (e) => {
  const files = [...(e.clipboardData?.items || [])].filter((i) => i.kind === "file").map((i) => i.getAsFile()).filter(Boolean);
  if (!files.length) return;
  e.preventDefault();
  uploadAll(files.map((f, n) => f.name && f.name !== "image.png" ? f
    : new File([f], `pasted-${new Date().toISOString().slice(11, 19).replace(/:/g, "")}${n ? "-" + n : ""}.png`, { type: f.type })));
});

// ------------------------------------------------------------------ "send this to the AI?"
function askConsent(files) {
  return new Promise((resolve) => {
    const names = files.map((f) => f.name).join(", ");
    $("consent-text").textContent = `To answer about ${names}, I need to send what's in it to Gemini (Google), with Groq as a backup. ` +
      "Otherwise it stays on this laptop, and I can only read its text out to you.";
    $("consent").hidden = false;
    const done = async (allow, always) => {
      $("consent").hidden = true;
      cleanup();
      try {
        for (const f of files) await api("POST", `/api/uploads/${f.id}/consent`, { allow, always });
        if (always) loadSettings();
      } catch (err) { toast(err.message); resolve(false); return; }
      resolve(true);
    };
    const once = () => done(true, false), always = () => done(true, true), no = () => done(false, false);
    function cleanup() {
      $("consent-once").removeEventListener("click", once);
      $("consent-always").removeEventListener("click", always);
      $("consent-no").removeEventListener("click", no);
    }
    $("consent-once").addEventListener("click", once);
    $("consent-always").addEventListener("click", always);
    $("consent-no").addEventListener("click", no);
    $("consent-once").focus();
  });
}

function confirmBox(text) {
  return new Promise((resolve) => {
    $("confirm-text").textContent = text;
    $("confirm").hidden = false;
    const finish = (value) => () => {
      $("confirm").hidden = true;
      $("confirm-yes").onclick = $("confirm-no").onclick = null;
      resolve(value);
    };
    $("confirm-yes").onclick = finish(true);
    $("confirm-no").onclick = finish(false);
  });
}

// ------------------------------------------------------------------ settings
function showVoice(on) {
  $("voice").setAttribute("aria-pressed", on ? "true" : "false");
  $("voice").title = on ? "Jarvis's voice: on" : "Jarvis's voice: off (replies show here only)";
  const sw = document.querySelector('[data-setting="voice"]');
  if (sw) sw.checked = !!on;
  ui.settings.voice = !!on;
}

function showSettings(s) {
  ui.settings = s;
  const hint = $("hotkey-hint");
  if (hint) {
    const keys = (s.hotkey || "").split("+").filter(Boolean)
      .map((k) => k.length === 1 ? k.toUpperCase() : k.charAt(0).toUpperCase() + k.slice(1)).join("+");
    hint.textContent = keys ? `${keys} opens it any time` : "";
  }
  document.querySelectorAll("input.switch[data-setting]").forEach((el) => { el.checked = !!s[el.dataset.setting]; });
  document.querySelectorAll(".seg[data-setting]").forEach((seg) => {
    seg.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.value === s[seg.dataset.setting]));
  });
  showVoice(s.voice);
  $("brand-name").textContent = s.assistant || "Jarvis";
  document.title = s.assistant || "Jarvis";
  $("mic").disabled = !s.mic;
  $("mic").title = s.mic ? "Talk to Jarvis (like saying Hey Jarvis)" : "No microphone: type instead";
}

async function loadSettings() { try { showSettings(await api("GET", "/api/settings")); } catch (_) { /* offline */ } }

async function saveSetting(name, value) {
  try { showSettings(await api("POST", "/api/settings", { [name]: value })); }
  catch (err) { toast(err.message); loadSettings(); }
}

document.querySelectorAll("input.switch[data-setting]").forEach((el) => {
  el.addEventListener("change", () => saveSetting(el.dataset.setting, el.checked));
});
document.querySelectorAll(".seg[data-setting]").forEach((seg) => {
  seg.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b) saveSetting(seg.dataset.setting, b.dataset.value);
  });
});

function setTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  localStorage.setItem("jarvis-theme", dark ? "dark" : "light");
  $("dark").checked = dark;
}
setTheme(localStorage.getItem("jarvis-theme") === "dark");
$("dark").addEventListener("change", (e) => setTheme(e.target.checked));

$("open-settings").addEventListener("click", () => { $("settings").hidden = false; closeSide(); refreshUploads(); });
$("close-settings").addEventListener("click", () => { $("settings").hidden = true; });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  $("settings").hidden = true; closeSide();
});

async function refreshUploads() {
  try {
    const files = await api("GET", "/api/uploads");
    const kb = files.reduce((n, f) => n + f.size, 0) / 1024;
    $("upload-count").textContent = files.length ? `${files.length} file${files.length > 1 ? "s" : ""}, ${kb > 1024 ? (kb / 1024).toFixed(1) + " MB" : Math.round(kb) + " KB"}` : "None";
  } catch (_) { /* ignore */ }
}

$("delete-uploads").addEventListener("click", async () => {
  if (!(await confirmBox("Delete every uploaded file from this laptop?"))) return;
  try {
    const r = await api("DELETE", "/api/uploads");
    ui.pinned = []; renderPins(); refreshUploads();
    toast(`Deleted ${r.deleted} file${r.deleted === 1 ? "" : "s"}`);
  } catch (err) { toast(err.message); }
});

$("clear-history").addEventListener("click", async () => {
  if (!(await confirmBox("Delete all past chats, and what Jarvis remembers of this conversation?"))) return;
  try { await api("DELETE", "/api/chats"); renderChat(null); loadChats(); toast("History cleared"); }
  catch (err) { toast(err.message); }
});

// ------------------------------------------------------------------ chats sidebar
function ago(seconds) {
  const s = Date.now() / 1000 - seconds;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(seconds * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

async function loadChats() {
  try {
    const { chats, current } = await api("GET", "/api/chats");
    ui.chatId = current;
    const list = $("chat-list");
    list.innerHTML = chats.length ? "" : '<div class="none">No chats yet</div>';
    for (const c of chats) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chat-item" + (c.id === current ? " active" : "");
      b.dataset.id = c.id;
      b.innerHTML = `<b>${esc(c.title)}</b><small>${ago(c.updated)} · ${c.count} messages</small>`;
      list.appendChild(b);
      if (c.id === current) $("chat-title").textContent = c.title;
    }
  } catch (_) { /* ignore */ }
}

$("chat-list").addEventListener("click", async (e) => {
  const item = e.target.closest(".chat-item");
  if (!item) return;
  try { renderChat(await api("POST", `/api/chats/${item.dataset.id}/open`)); loadChats(); closeSide(); }
  catch (err) { toast(err.message); }
});

$("new-chat").addEventListener("click", async () => {
  try { renderChat(await api("POST", "/api/chats/new")); ui.pinned = []; renderPins(); loadChats(); closeSide(); $("input").focus(); }
  catch (err) { toast(err.message); }
});

function closeSide() { $("app").classList.remove("side-open"); $("scrim").hidden = true; }
$("menu").addEventListener("click", () => { $("app").classList.add("side-open"); $("scrim").hidden = false; });
$("scrim").addEventListener("click", closeSide);

// ------------------------------------------------------------------ the composer, mic, voice
$("form").addEventListener("submit", (e) => { e.preventDefault(); if (!$("send").disabled) send($("input").value.trim()); });
$("input").addEventListener("input", () => { growInput(); updateSend(); });
$("input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("form").requestSubmit(); }
});
$("suggestions").addEventListener("click", (e) => {
  const chip = e.target.closest(".chip");
  if (chip) send(chip.textContent);
});
$("mic").addEventListener("click", async () => {
  try { await api("POST", "/api/mic"); }
  catch (err) { toast(err.status === 409 ? "No microphone is connected. Type instead." : err.message); }
});
$("voice").addEventListener("click", async () => {
  const on = $("voice").getAttribute("aria-pressed") !== "true";
  try { const r = await api("POST", "/api/voice", { on }); showVoice(r.voice); toast(r.voice ? "Voice on" : "Voice off: replies show here only", 2200); }
  catch (err) { toast(err.message); }
});

// ------------------------------------------------------------------ start
(async function start() {
  if (!TOKEN) { toast("Open the chat from the Jarvis tray menu.", 10000); return; }
  try {
    const s = await api("GET", "/api/state");
    showSettings(s.settings);
    renderChat(s.chat);
    setState(s.state);
  } catch (err) {
    toast(err.status === 401 ? "This window is from an older Jarvis. Open the chat again from the tray menu." : err.message, 10000);
    return;
  }
  // the live connection never ends: open it after "load", so the window doesn't look like it's still loading
  if (document.readyState === "complete") connect(); else window.addEventListener("load", connect, { once: true });
  loadChats();
  refreshUploads();
  $("input").focus();
})();
