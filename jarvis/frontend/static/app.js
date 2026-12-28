// Jarvis's main window: messages, the composer, files, past chats. Talks only to the local Jarvis server (127.0.0.1)
// with this launch's token. The mic, the camera and the pop-up lists are in talk.js, the settings in settings.js.
"use strict";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const TOKEN = params.get("t") || sessionStorage.getItem("jarvis-token") || "";
const OPEN_SETTINGS = params.get("settings") === "1";
if (params.get("t")) {
  sessionStorage.setItem("jarvis-token", params.get("t"));
  history.replaceState(null, "", "/");  // the token stays out of the address bar
}

const STATES = {
  idle: "Ready", waiting: "Waiting for “Hey Jarvis”", listening: "Listening…", thinking: "Thinking…",
  speaking: "Speaking…", stopped: "Stopped", finishing: "Finishing this step…", sleeping: "Sleeping", "mic-off": "Mic muted", "mic-problem": "Mic problem",
  offline: "Not connected",
};
const svg = (path) => `<svg viewBox="0 0 24 24" aria-hidden="true">${path}</svg>`;
const ICON = {
  doc: svg('<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5"/>'),
  x: svg('<path d="M6 6l12 12M18 6 6 18"/>'),
  trash: svg('<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>'),
  pin: svg('<path d="M9 4h6l-1 6 3 3H7l3-3zM12 13v7"/>'),
  copy: svg('<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a1 1 0 0 1 1-1h9"/>'),
  say: svg('<path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/>'),
  edit: svg('<path d="M4 20h4L19 9l-4-4L4 16zM13 7l4 4"/>'),
  again: svg('<path d="M20 11a8 8 0 1 0-2 6"/><path d="M20 4v7h-7"/>'),
};
// where a message came from, if it wasn't typed here
const FROM = { voice: { icon: "\u{1F3A4}", mine: "said out loud", his: "voice" },
  telegram: { icon: "\u{1F4F1}", mine: "from your phone", his: "Telegram" } };

const ui = {
  settings: {}, pinned: [], sending: false, busy: false, editing: null, asking: false, turnBubbles: new Map(), lastHim: null, chatId: null,
  about: null, state: "idle", partial: null, online: false,
};

// ------------------------------------------------------------------ talking to the server
async function api(method, path, body, headers = {}) {
  const init = { method, headers: { "X-Jarvis-Token": TOKEN, ...headers } };
  if (body !== undefined) {
    if (body instanceof Blob) init.body = body;
    else { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
  }
  let res;
  try { res = await fetch(path, init); }
  catch (_) { throw new Error("Jarvis isn't answering. Is it still running?"); }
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
  return div.innerHTML.replace(/"/g, "&quot;");
}

function rawUrl(id) { return `/api/uploads/${id}/raw?t=${encodeURIComponent(TOKEN)}`; }

function button(cls, icon, label) {
  const b = document.createElement("button");
  b.type = "button"; b.className = cls; b.title = label;
  b.setAttribute("aria-label", label);
  b.innerHTML = icon;
  return b;
}

// ------------------------------------------------------------------ dialogs: focus goes in, stays in, and comes back
const focusBack = new Map();
function openDialog(el, first) {
  focusBack.set(el, document.activeElement);
  el.hidden = false;
  (first || el.querySelector("button, input, [tabindex]"))?.focus();
}
function closeDialog(el) {
  if (el.hidden) return;
  el.hidden = true;
  const back = focusBack.get(el);
  focusBack.delete(el);
  if (back && back.isConnected) back.focus();
}
document.addEventListener("keydown", (e) => {
  if (e.key !== "Tab") return;
  const open = [...document.querySelectorAll('[aria-modal="true"]')].filter((d) => !d.hidden).pop();
  if (!open) return;
  const items = [...open.querySelectorAll('button, input, select, textarea, a[href], [tabindex="0"]')]
    .filter((n) => !n.disabled && n.offsetParent !== null);
  if (!items.length) return;
  const first = items[0], last = items[items.length - 1];
  if (!open.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
  else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
});

// {yes: button label, type: a word that must be typed first}
function confirmBox(text, { yes = "Yes, delete", type = "" } = {}) {
  return new Promise((resolve) => {
    const input = $("confirm-input"), ok = $("confirm-yes");
    $("confirm-text").textContent = type ? `${text} Type ${type} to go ahead.` : text;
    ok.textContent = yes;
    input.hidden = !type; input.value = "";
    input.setAttribute("aria-label", `Type ${type}`);
    ok.disabled = !!type;
    input.oninput = () => { ok.disabled = input.value.trim() !== type; };
    const finish = (value) => () => {
      ok.onclick = $("confirm-no").onclick = confirmBox.cancel = null;
      closeDialog($("confirm"));
      resolve(value);
    };
    ok.onclick = finish(true);
    $("confirm-no").onclick = confirmBox.cancel = finish(false);
    openDialog($("confirm"), type ? input : $("confirm-no"));
  });
}

// ------------------------------------------------------------------ messages
function scrollDown(force = true) {
  const box = $("messages");
  if (!force && box.scrollHeight - box.scrollTop - box.clientHeight > 240) return;  // reading something further up
  requestAnimationFrame(() => { box.scrollTop = box.scrollHeight; });
}

const clock = (at) => new Date((at || Date.now() / 1000) * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

function metaLine(source, whose, at) {
  const meta = document.createElement("div");
  meta.className = "meta";
  const from = FROM[source];
  if (from) {
    const icon = document.createElement("span");
    icon.className = "from"; icon.textContent = from.icon; icon.setAttribute("aria-hidden", "true");
    meta.append(icon, ` ${from[whose]}`);
  }
  const time = document.createElement("time");
  const when = new Date((at || Date.now() / 1000) * 1000);
  time.dateTime = when.toISOString();
  time.title = when.toLocaleString();
  time.textContent = clock(at);
  meta.appendChild(time);
  return meta;
}

function docChip(name) {
  const chip = document.createElement("span");
  chip.className = "doc-chip";
  chip.innerHTML = `${ICON.doc}<span>${esc(name)}</span>`;
  return chip;
}

function addMine(text, source, files, at) {
  $("empty").hidden = true;
  dropPartial();
  const el = document.createElement("div");
  el.className = "msg me";
  const col = document.createElement("div");
  col.className = "col";
  if (files && files.length) {
    const box = document.createElement("div");
    box.className = "attached";
    for (const f of files) {
      if (f.kind !== "image") { box.appendChild(docChip(f.name)); continue; }
      const img = document.createElement("img");
      img.alt = f.name; img.src = rawUrl(f.id); img.loading = "lazy";
      img.addEventListener("error", () => img.replaceWith(docChip(`${f.name} (deleted)`)));
      img.addEventListener("load", () => scrollDown(false));
      box.appendChild(img);
    }
    col.appendChild(box);
  }
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;
  const meta = metaLine(source, "mine", at);
  const edit = button("act edit", ICON.edit, "Edit and send again");
  edit.dataset.act = "edit";
  meta.prepend(edit);
  col.append(bubble, meta);
  el.appendChild(col);
  el.said = text;
  $("messages").appendChild(el);
  ui.lastHim = null;
  offerEdit();
  scrollDown();
}

// only your last message can be edited
function offerEdit() {
  const mine = [...$("messages").querySelectorAll(".msg.me:not(.partial)")];
  mine.forEach((el, i) => { el.querySelector(".act.edit").hidden = i < mine.length - 1; });
}

function startEdit(el) {
  if (ui.editing) stopEdit();
  ui.editing = { el, draft: $("input").value };
  el.classList.add("editing");
  $("editing").hidden = false;
  $("input").value = el.said;
  growInput(); updateSend();
  $("input").focus();
  $("input").setSelectionRange(el.said.length, el.said.length);
}
function stopEdit(sent) {
  if (!ui.editing) return;
  const { el, draft } = ui.editing;
  ui.editing = null;
  el.classList.remove("editing");
  $("editing").hidden = true;
  if (!sent) $("input").value = draft;  // what you were typing before
  growInput(); updateSend();
}
$("editing-close").addEventListener("click", () => { stopEdit(); $("input").focus(); });

// a reply you stopped half-way
function markStopped(el) {
  if (!el || el.querySelector(".stopped")) return;
  const tag = document.createElement("span");
  tag.className = "stopped"; tag.textContent = "(stopped)";
  el.querySelector(".bubble").append(" ", tag);
}

// your words while you're still talking
function showPartial(text) {
  if (!ui.partial) {
    $("empty").hidden = true;
    const el = document.createElement("div");
    el.className = "msg me partial";
    el.setAttribute("aria-hidden", "true");  // the final words are read out, not every guess
    el.innerHTML = '<div class="col"><div class="bubble"></div></div>';
    $("messages").appendChild(el);
    ui.partial = el;
  }
  clearTimeout(showPartial.timer);
  ui.partial.querySelector(".bubble").textContent = text;
  scrollDown(false);
}
function dropPartial() {
  clearTimeout(showPartial.timer);
  if (ui.partial) ui.partial.remove();
  ui.partial = null;
  if (!$("messages").querySelector(".msg, .note")) $("empty").hidden = false;
}

function addNote(text) {
  $("empty").hidden = true;
  const el = document.createElement("div");
  el.className = "note";
  el.setAttribute("role", "note");
  el.innerHTML = `<b>Tip</b> ${esc(text)}`;
  $("messages").appendChild(el);
  scrollDown();
}

function himBubble(turn, source, at) {
  if (turn != null && ui.turnBubbles.has(turn)) return ui.turnBubbles.get(turn);
  if (turn == null && ui.lastHim && ui.lastHim.dataset.open === "1") return ui.lastHim;
  $("empty").hidden = true;
  const el = document.createElement("div");
  el.className = "msg him";
  el.dataset.open = "1";
  el.innerHTML = '<div class="avatar" aria-hidden="true"><span class="eye"></span><span class="eye"></span></div>' +
    '<div class="col"><div class="bubble"></div><div class="foot"></div></div>';
  const foot = el.querySelector(".foot");
  const acts = document.createElement("div");
  acts.className = "acts";
  const copy = button("act", ICON.copy, "Copy"), say = button("act", ICON.say, "Say it again"),
    again = button("act again", ICON.again, "Regenerate");
  copy.dataset.act = "copy"; say.dataset.act = "say"; again.dataset.act = "again"; again.hidden = true;
  acts.append(copy, say, again);
  foot.append(metaLine(source, "his", at), acts);
  el.parts = [];
  $("messages").appendChild(el);
  if (turn != null) ui.turnBubbles.set(turn, el);
  ui.lastHim = el;
  return el;
}

function addHis(event, animate = true) {
  const { text, turn, source, md } = event;
  const el = himBubble(turn, source, event.at);
  const bubble = el.querySelector(".bubble");
  if (md) {
    const block = document.createElement("div");
    block.className = "md" + (animate ? " sentence" : "");
    block.appendChild(Markdown.render(text));
    bubble.appendChild(block);
  } else {
    const span = document.createElement("span");
    if (animate) span.className = "sentence";
    span.textContent = (el.parts.length ? " " : "") + text;
    bubble.appendChild(span);
  }
  if (el.parts.length) el.parts.push(md ? "\n\n" : " ");
  el.parts.push(text);
  if (turn != null) el.classList.add("streaming");
  scrollDown(false);
}

function offerAgain(el, on) {
  document.querySelectorAll(".act.again").forEach((b) => { b.hidden = true; });  // only the last answer
  if (el && on) el.querySelector(".act.again").hidden = false;
}

function endTurn(event) {
  const el = ui.turnBubbles.get(event.turn);
  if (el) { el.classList.remove("streaming"); el.dataset.open = "0"; ui.turnBubbles.delete(event.turn); }
  if (event.stopped) markStopped(el);
  if (ui.turn && event.turn !== ui.turn) return;  // an older turn that just left: the new one is still going
  setAsking(false);
  offerAgain(el, event.again);
  setTyping("");
}

$("messages").addEventListener("click", async (e) => {
  const code = e.target.closest(".copy-code");
  if (code) {
    await copyText(code.closest(".code").querySelector("pre").textContent);
    code.textContent = "Copied"; setTimeout(() => { code.textContent = "Copy"; }, 1600);
    return;
  }
  const act = e.target.closest(".act");
  if (!act) return;
  if (act.dataset.act === "edit") { startEdit(act.closest(".msg")); return; }
  const text = act.closest(".msg").parts.join("");
  try {
    if (act.dataset.act === "copy") { await copyText(text); toast("Copied", 1400); }
    else if (act.dataset.act === "say") await api("POST", "/api/speak", { text });
    else { act.hidden = true; setTyping("Thinking…"); await api("POST", "/api/regenerate"); }
  } catch (err) { setTyping(""); toast(err.message); }
});

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (_) { throw new Error("Windows didn't let me copy that. Select it and press Ctrl+C."); }
}

function renderChat(chat) {
  const box = $("messages");
  box.querySelectorAll(".msg, .note").forEach((m) => m.remove());
  ui.turnBubbles.clear(); ui.lastHim = null; ui.partial = null;
  if (ui.editing) stopEdit(true);
  ui.chatId = chat ? chat.id : null;
  setAbout(null);
  $("chat-title").textContent = (chat && chat.title) || "New chat";
  const messages = (chat && chat.messages) || [];
  $("empty").hidden = messages.length > 0;
  for (const m of messages) {
    if (m.role === "user") { addMine(m.text, m.source, m.files, m.at); continue; }
    addHis({ ...m, turn: null }, false);
    if (m.stopped) markStopped(ui.lastHim);
  }
  if (ui.lastHim) {
    ui.lastHim.dataset.open = "0";
    offerAgain(ui.lastHim, ["ai", "chat direct", "chat follow-up", "roast me", "roast again", "compliment me",
      "file answer", "roast photo"].includes(messages[messages.length - 1].skill));
  }
  scrollDown();
}

function setTyping(text) {
  $("typing").hidden = !text;
  $("typing-text").textContent = text || "";
}

// ------------------------------------------------------------------ live events (what he says, his state)
function setState(state) {
  ui.state = state;
  $("status").dataset.state = state;
  $("mini-orb").dataset.state = state;
  $("talk").dataset.state = state;
  const name = ui.settings.assistant || "Jarvis";
  $("status-text").textContent = state === "waiting" ? `Waiting for “Hey ${name}”` : STATES[state] || "Ready";
  $("talk-state").textContent = { waiting: "Listening…", idle: "Listening…" }[state] || STATES[state];
  $("mic").classList.toggle("live", state === "listening");
  document.body.classList.toggle("speaking", state === "speaking");
  ui.busy = state === "speaking" || state === "thinking";
  $("talk-stop").hidden = !ui.busy;
  updateSend();
  if (state === "thinking" && !$("typing-text").textContent) setTyping("Thinking…");
  if (state !== "thinking" && $("typing-text").textContent === "Thinking…") setTyping("");
  if (state === "mic-problem") showBanner("I can't hear anything from the microphone. Check that it's plugged in, or pick another one.",
    "Microphone settings", () => openSettings("voice"));
  else if (ui.online) hideBanner();
}

function showBanner(text, label, run) {
  $("banner-text").textContent = text;
  $("banner-action").hidden = !label;
  $("banner-action").textContent = label || "";
  $("banner-action").onclick = run || null;
  $("banner").hidden = false;
}
function hideBanner() { $("banner").hidden = true; }

function onEvent(event) {
  switch (event.type) {
    case "state": setState(event.value); break;
    case "turn": ui.turn = event.turn; break;  // the newest one: an older one may still be leaving
    case "user":
      if (event.source === "web" && !event.answer) {  // the server has it (and has dropped the one it replaces)
        const sent = $("messages").querySelector(".msg.fresh");
        if (sent) sent.classList.remove("fresh");
      }
      if (event.answer || event.source in FROM) addMine(event.text, event.source, event.files, event.at);
      if (event.answer) setAsking(false);
      if (event.source === "voice") ui.turn = event.turn;
      if (event.source === "voice") talkHeard(event.text, true);
      break;
    case "say":
      if (event.filler) { setTyping(event.text); break; }
      setTyping("");
      addHis(event);
      talkSaid(event);
      break;
    case "partial": showPartial(event.text); talkHeard(event.text, false); break;
    case "level":
      setLevel(event.value);
      if (!event.value && ui.partial) showPartial.timer = setTimeout(dropPartial, 6000);  // nothing came of it
      break;
    case "turn_end": endTurn(event); loadChats(); break;
    case "again": {
      const mine = [...$("messages").querySelectorAll(".msg.me")].pop();
      while (mine && mine.nextElementSibling) mine.nextElementSibling.remove();
      ui.lastHim = null;
      break;
    }
    case "edited": {  // your last message is being replaced: it and its answer go
      const old = [...$("messages").querySelectorAll(".msg.me:not(.partial):not(.fresh)")].pop();
      while (old && old.nextElementSibling && !old.nextElementSibling.classList.contains("fresh")) old.nextElementSibling.remove();
      if (old) old.remove();
      ui.lastHim = null;
      offerEdit();
      break;
    }
    case "ask": setAsking(true); break;
    case "voice": showVoice(event.on); break;
    case "voice_chat": showTalk(event.on); break;
    case "settings": loadSettings(); break;
    case "open_settings": openSettings(); break;
    case "job": onJob(event); break;
    case "notice": addNote(event.text); break;
  }
}

function setAsking(on) {
  ui.asking = on;
  $("asking").hidden = !on;
  if (on && $("talk").hidden && $("settings").hidden) $("input").focus();
  updateSend();
}
$("asking").addEventListener("click", (e) => { const b = e.target.closest("[data-answer]"); if (b) send(b.dataset.answer); });

let source = null;
function connect() {
  if (source) source.close();
  source = new EventSource(`/api/events?t=${encodeURIComponent(TOKEN)}`);
  source.onopen = async () => {
    const back = !ui.online;
    ui.online = true;
    hideBanner();
    if (back && connect.lost) { connect.lost = false; await sync(); toast("Connected again", 1800); }
  };
  source.onmessage = (msg) => {
    let event;
    try { event = JSON.parse(msg.data); } catch (_) { return; }
    onEvent(event);
  };
  source.onerror = () => {
    ui.online = false; connect.lost = true;
    setState("offline");
    showTalk(false);
    showBanner("Jarvis isn't running, or is restarting. This window reconnects by itself.");
    if (source.readyState === EventSource.CLOSED) setTimeout(connect, 3000);
  };
}

async function sync() {
  const s = await api("GET", "/api/state");
  showSettings(s.settings);
  renderChat(s.chat);
  setState(s.state);
  showTalk(!!s.settings.voice_chat);
  loadChats();
}

// ------------------------------------------------------------------ sending
function updateSend() {
  const hasText = $("input").value.trim().length > 0;
  const uploading = ui.pinned.some((f) => f.uploading);
  const nothing = !hasText && !ui.pinned.length;
  // while Jarvis is busy the button is Stop; with something typed it's Send again (that stops him, then answers it)
  const stop = nothing && (ui.busy || ui.sending);
  const send = $("send");
  send.classList.toggle("is-stop", stop);
  send.title = stop ? "Stop (Esc)" : ui.busy ? "Stop this and send (Enter)" : "Send (Enter)";
  send.setAttribute("aria-label", stop ? "Stop" : "Send");
  send.disabled = !stop && (uploading || nothing);
  $("stop").hidden = !ui.busy || stop;  // the one in the header takes over while the button says Send
}

function growInput() {
  const input = $("input");
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 180) + "px";
}

// the files the last question was about: the next one is about them too, until you say otherwise
function setAbout(files) {
  ui.about = files && files.length ? files : null;
  $("about").hidden = !ui.about;
  if (!ui.about) return;
  const image = ui.about.find((f) => f.kind === "image");
  $("about-img").hidden = !image;
  if (image) $("about-img").src = rawUrl(image.id);
  $("about-text").textContent = `Still asking about ${ui.about.map((f) => f.name).join(", ")}`;
}
$("about-close").addEventListener("click", () => { setAbout(null); $("input").focus(); });

async function send(text) {
  const answering = ui.asking, edit = !answering && !!ui.editing;
  const shown = answering ? [] : ui.pinned.filter((f) => !f.uploading);
  const followup = !answering && !edit && !shown.length && !!ui.about && !!text;
  const files = (followup ? ui.about : shown).map((f) => f.id);
  if (!text && !files.length) return;
  if (edit) stopEdit(true);
  if (!answering) addMine(text || (shown.every((f) => f.kind === "image") ? "What's in this picture?" : "Give me a short summary of this."), "web", shown);
  const mineNow = answering ? null : [...$("messages").querySelectorAll(".msg.me")].pop();
  if (mineNow) mineNow.classList.add("fresh");
  if (!answering) setTyping("Thinking…");
  $("input").value = ""; growInput();
  const ticket = {};
  if (!answering) ui.sending = ticket;
  updateSend();
  if (shown.length) { ui.pinned = ui.pinned.filter((f) => f.uploading); renderPins(); setAbout(shown); }
  try {
    await api("POST", "/api/chat", { text, files, followup, edit });
  } catch (err) {
    setTyping("");
    if (mineNow) mineNow.classList.remove("fresh");
    if (err.status === 409 && err.data && err.data.needs_consent) {
      if (mineNow) mineNow.remove();
      offerEdit();
      ui.sending = false;
      if (shown.length) { ui.pinned = [...shown, ...ui.pinned]; renderPins(); setAbout(null); }
      if (await askConsent(err.data.needs_consent)) return send(text);
      $("input").value = text; growInput(); updateSend();
      return;
    }
    if (/upload it again/.test(err.message)) setAbout(null);
    toast(err.message);
  } finally {
    if (ui.sending === ticket) ui.sending = false;
    updateSend();
  }
}

// ------------------------------------------------------------------ files: pick, drop, paste
function renderPins() {
  const tray = $("file-tray");
  tray.innerHTML = "";
  ui.pinned.forEach((f, i) => {
    const el = document.createElement("div");
    el.className = "pin" + (f.uploading ? " uploading" : "");
    el.dataset.index = i;
    const thumb = f.kind === "image" && f.id ? `<img src="${rawUrl(esc(f.id))}" alt="">`
      : `<span class="ext-box">${esc((f.name.split(".").pop() || "").slice(0, 4))}</span>`;
    const sub = f.uploading ? "" : `${Math.max(1, Math.round(f.size / 1024))} KB${f.kind === "image" ? " · photo" : ""}`;
    el.innerHTML = `${thumb}<span class="info"><span class="name">${esc(f.name)}</span><span class="sub">${sub}</span></span>`;
    if (!f.uploading) {
      const x = button("", ICON.x, `Remove ${f.name}`);
      x.dataset.act = "remove";
      el.appendChild(x);
    }
    tray.appendChild(el);
  });
  updateSend();
}

$("file-tray").addEventListener("click", async (e) => {
  const x = e.target.closest("button");
  if (!x) return;
  const [file] = ui.pinned.splice(Number(x.closest(".pin").dataset.index), 1);
  renderPins();
  $("input").focus();
  if (file && file.id) { try { await api("DELETE", `/api/uploads/${file.id}`); } catch (err) { toast(err.message); } }
});

async function upload(file) {
  const pending = { name: file.name || "pasted-image.png", kind: (file.type || "").startsWith("image/") ? "image" : "document", size: file.size, uploading: true };
  ui.pinned.push(pending); renderPins();
  try {
    const meta = await api("POST", "/api/upload", file, { "X-File-Name": encodeURIComponent(pending.name), "Content-Type": "application/octet-stream" });
    Object.assign(pending, meta, { uploading: false });
    setAbout(null);
  } catch (err) {
    ui.pinned.splice(ui.pinned.indexOf(pending), 1);
    toast(err.message, 5000);
  }
  renderPins();
}

function uploadAll(files) {
  for (const f of files) upload(f);
  $("input").focus();
}
const stamp = () => new Date().toTimeString().slice(0, 8).replace(/:/g, "");

$("attach").addEventListener("click", () => $("file-input").click());
$("file-input").addEventListener("change", (e) => { uploadAll([...e.target.files]); e.target.value = ""; });

let dragDepth = 0;
const dragsFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
window.addEventListener("dragenter", (e) => { if (dragsFiles(e)) { e.preventDefault(); dragDepth++; $("drop").hidden = false; } });
window.addEventListener("dragover", (e) => { if (dragsFiles(e)) e.preventDefault(); });
window.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $("drop").hidden = true; });
window.addEventListener("drop", (e) => {
  if (!dragsFiles(e)) return;
  e.preventDefault(); dragDepth = 0; $("drop").hidden = true;
  if (e.dataTransfer.files.length) uploadAll([...e.dataTransfer.files]);
});
window.addEventListener("paste", (e) => {
  const files = [...(e.clipboardData?.items || [])].filter((i) => i.kind === "file").map((i) => i.getAsFile()).filter(Boolean);
  if (!files.length || !$("settings").hidden) return;
  if (e.clipboardData.getData("text/plain")) return;  // text copied from Word brings a picture of itself along
  e.preventDefault();
  uploadAll(files.map((f, n) => f.name && f.name !== "image.png" ? f
    : new File([f], `pasted-${stamp()}${n ? "-" + n : ""}.png`, { type: f.type })));
});

// ------------------------------------------------------------------ "send this to the AI?"
function askConsent(files) {
  return new Promise((resolve) => {
    $("consent-text").textContent = `To answer about ${files.map((f) => f.name).join(", ")}, I need to send what's in it to Gemini (Google), with Groq as a backup. ` +
      "Otherwise it stays on this laptop, and I can only read its text out to you.";
    const done = async (allow, always) => {
      $("consent-once").onclick = $("consent-always").onclick = $("consent-no").onclick = askConsent.cancel = null;
      closeDialog($("consent"));
      if (allow === null) { resolve(false); return; }
      try {
        for (const f of files) await api("POST", `/api/uploads/${f.id}/consent`, { allow, always });
        if (always) loadSettings();
      } catch (err) { toast(err.message); resolve(false); return; }
      resolve(true);
    };
    $("consent-once").onclick = () => done(true, false);
    $("consent-always").onclick = () => done(true, true);
    $("consent-no").onclick = () => done(false, false);
    askConsent.cancel = () => done(null);
    openDialog($("consent"), $("consent-once"));
  });
}

// ------------------------------------------------------------------ the quick settings the main window shows
function showVoice(on) {
  $("voice").setAttribute("aria-pressed", on ? "true" : "false");
  $("voice").title = on ? "Voice: on" : "Voice: off (replies show here only)";
  ui.settings.voice = !!on;
}

function showSettings(s) {
  ui.settings = s;
  const name = s.assistant || "Jarvis";
  showVoice(s.voice);
  $("brand-name").textContent = $("assistant-name").textContent = document.title = name;
  $("input").placeholder = `Message ${name}...`;
  $("mic").disabled = !s.mic;
  if (!s.mic) $("mic").title = "No microphone: type instead";
  const language = s.language === "english" ? "English" : "Hindi", friend = s.personality === "friend";
  $("quick-language").textContent = `🌐 ${language}`;
  $("quick-language").title = `Speaking ${language}. Switch to ${s.language === "english" ? "Hindi" : "English"}`;
  $("quick-personality").textContent = friend ? "😎 Friend" : "👔 Professional";
  $("quick-personality").title = friend ? "Switch to professional" : "Switch to friend";
}

async function loadSettings() { try { showSettings(await api("GET", "/api/settings")); } catch (_) { /* offline */ } }

async function saveSetting(name, value) {
  try { showSettings(await api("POST", "/api/settings", { [name]: value })); return true; }
  catch (err) { toast(err.message); return false; }
}

const darkSystem = matchMedia("(prefers-color-scheme: dark)");
const themeChoice = () => localStorage.getItem("jarvis-theme") || "system";
function setTheme(choice) {
  localStorage.setItem("jarvis-theme", choice);
  document.documentElement.dataset.theme = choice === "dark" || (choice === "system" && darkSystem.matches) ? "dark" : "light";
}
setTheme(themeChoice());
darkSystem.addEventListener("change", () => setTheme(themeChoice()));

// ------------------------------------------------------------------ chats sidebar
function ago(seconds) {
  const s = Date.now() / 1000 - seconds;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(seconds * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function chatRow(c, current) {
  const row = document.createElement("div");
  row.className = "chat-row" + (c.id === current ? " active" : "");
  row.dataset.id = c.id;
  const open = document.createElement("button");
  open.type = "button"; open.className = "chat-item"; open.dataset.act = "open";
  if (c.id === current) open.setAttribute("aria-current", "true");
  open.innerHTML = `<b>${esc(c.title)}</b><small>${esc(c.found || ago(c.updated))}</small>`;
  const pin = button("row-act pin-act", ICON.pin, c.pinned ? "Unpin this chat" : "Pin this chat");
  pin.dataset.act = "pin"; pin.setAttribute("aria-pressed", c.pinned ? "true" : "false");
  const del = button("row-act", ICON.trash, "Delete this chat");
  del.dataset.act = "delete";
  row.append(open, pin, del);
  return row;
}

let chatsAsked = 0;
async function loadChats() {
  const asked = ++chatsAsked, query = $("search").value.trim();
  try {
    const { chats, current } = await api("GET", `/api/chats?q=${encodeURIComponent(query)}`);
    if (asked !== chatsAsked) return;  // a newer search is on its way
    ui.chatId = current;
    const list = $("chat-list");
    list.innerHTML = "";
    if (!chats.length) list.innerHTML = `<div class="none">${query ? "Nothing found" : "No chats yet"}</div>`;
    const group = (title, items) => {
      if (!items.length) return;
      const label = document.createElement("div");
      label.className = "side-label"; label.textContent = title;
      list.append(label, ...items.map((c) => chatRow(c, current)));
    };
    group("Pinned", chats.filter((c) => c.pinned));
    group(query ? "Found" : "Chats", chats.filter((c) => !c.pinned));
    const open = chats.find((c) => c.id === current);
    if (open) $("chat-title").textContent = open.title;
  } catch (_) { /* offline */ }
}

$("chat-list").addEventListener("click", async (e) => {
  const act = e.target.closest("[data-act]");
  if (!act) return;
  const id = act.closest(".chat-row").dataset.id;
  try {
    if (act.dataset.act === "open") { renderChat(await api("POST", `/api/chats/${id}/open`)); closeSide(); $("input").focus(); }
    else if (act.dataset.act === "pin") await api("POST", `/api/chats/${id}/pin`, { on: act.getAttribute("aria-pressed") !== "true" });
    else {
      if (!(await confirmBox("Delete this chat? It can't be brought back."))) return;
      const r = await api("DELETE", `/api/chats/${id}`);
      if (r.chat) renderChat(r.chat);
    }
    loadChats();
  } catch (err) { toast(err.message); }
});

$("search").addEventListener("input", () => { clearTimeout(loadChats.timer); loadChats.timer = setTimeout(loadChats, 180); });

async function newChat() {
  try { renderChat(await api("POST", "/api/chats/new")); ui.pinned = []; renderPins(); loadChats(); closeSide(); $("input").focus(); }
  catch (err) { toast(err.message); }
}
$("new-chat").addEventListener("click", newChat);

function openSide() { $("app").classList.add("side-open"); $("scrim").hidden = false; }
function closeSide() { $("app").classList.remove("side-open"); $("scrim").hidden = true; }
$("menu").addEventListener("click", () => { openSide(); $("new-chat").focus(); });
$("scrim").addEventListener("click", closeSide);

// ------------------------------------------------------------------ the composer
$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  if ($("send").disabled) return;
  if (!$("send").classList.contains("is-stop")) send($("input").value.trim());
  else if (e.submitter === $("send") && e.isTrusted !== false) stopAll();  // (Enter in the empty box does nothing)
});
$("input").addEventListener("input", () => { growInput(); updateSend(); });
$("input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("form").requestSubmit(); }
  if (e.key === "ArrowUp" && !$("input").value && !ui.editing) {  // like other chats: up arrow edits the last message
    const mine = [...$("messages").querySelectorAll(".msg.me:not(.partial)")].pop();
    if (mine) { e.preventDefault(); startEdit(mine); }
  }
});
$("suggestions").addEventListener("click", (e) => { const chip = e.target.closest(".chip"); if (chip) send(chip.textContent); });
$("voice").addEventListener("click", async () => {
  const on = $("voice").getAttribute("aria-pressed") !== "true";
  try { const r = await api("POST", "/api/voice", { on }); showVoice(r.voice); toast(r.voice ? "Voice on" : "Voice off: replies show here only", 2200); }
  catch (err) { toast(err.message); }
});
async function stopAll() { setTyping(""); try { await api("POST", "/api/stop"); } catch (err) { toast(err.message); } }
$("stop").addEventListener("click", stopAll);
$("talk-stop").addEventListener("click", stopAll);

// ------------------------------------------------------------------ keyboard
document.addEventListener("keydown", (e) => {
  const ctrl = (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey;
  if (ctrl && e.key.toLowerCase() === "n") { e.preventDefault(); newChat(); return; }
  if (ctrl && e.key.toLowerCase() === "k") { e.preventDefault(); closeSettings(); if (innerWidth <= 760) openSide(); $("search").focus(); $("search").select(); return; }
  if (e.key !== "Escape") return;
  // the front-most thing first; with nothing open, Esc stops Jarvis
  if (confirmBox.cancel) confirmBox.cancel();
  else if (askConsent.cancel) askConsent.cancel();
  else if (!$("shoot").hidden) closeCamera();
  else if (!$("pop").hidden) closePop(true);
  else if (!$("talk").hidden) endTalk();
  else if (!$("settings").hidden) closeSettings();
  else if ($("app").classList.contains("side-open")) closeSide();
  else if (document.activeElement === $("search") && $("search").value) { $("search").value = ""; loadChats(); }
  else if (ui.busy || ui.sending || ui.state === "listening") stopAll();
  else if (ui.editing) stopEdit();
});

// ------------------------------------------------------------------ start (once the other scripts are in)
document.addEventListener("DOMContentLoaded", async () => {
  if (!TOKEN) { showBanner("Open this window from the Jarvis tray menu."); return; }
  try { await sync(); }
  catch (err) {
    showBanner(err.status === 401 ? "This window is from an older Jarvis. Open it again from the tray menu." : err.message);
    return;
  }
  // the live connection never ends: open it after "load", so the window doesn't look like it's still loading
  if (document.readyState === "complete") connect(); else window.addEventListener("load", connect, { once: true });
  if (OPEN_SETTINGS) openSettings(); else $("input").focus();
});
