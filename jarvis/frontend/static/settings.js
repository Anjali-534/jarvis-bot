// Settings inside the window. The server describes each tab (jarvis/frontend/settings_panel.py: fields, buttons, lists);
// this only draws them and sends back what changed. Saved keys never reach this page: it only gets a masked hint.
"use strict";

const panel = { tabs: [], tab: null, current: "profile", dirty: false, job: null, confirmItems: {} };

async function openSettings(tab) {
  if (tab) panel.current = tab;
  closeSide();
  if ($("settings").hidden) openDialog($("settings"), $("close-settings"));
  $("tab-body").textContent = "Loading…";
  await loadPanel();
}

async function closeSettings() {
  if ($("settings").hidden) return;
  if (panel.dirty && !(await confirmBox("Close without saving your changes?", { yes: "Close" }))) return;
  panel.dirty = false;
  closeDialog($("settings"));
}

async function loadPanel() {
  const wanted = panel.current;  // one tab at a time: listing the PC's voices can take seconds
  try {
    const got = await api("GET", `/api/panel?tab=${encodeURIComponent(wanted)}`);
    if (wanted !== panel.current) return;  // another tab was picked meanwhile
    panel.tabs = got.tabs; panel.tab = got.tab;
    drawTabs(); drawTab();
  } catch (err) { if (wanted === panel.current) $("tab-body").textContent = err.message; }
}

$("open-settings").addEventListener("click", () => openSettings());
$("close-settings").addEventListener("click", closeSettings);
$("restart-now").addEventListener("click", () => act({ name: "restart" }));

// ------------------------------------------------------------------ the tabs
function drawTabs() {
  $("tabs").innerHTML = "";
  for (const t of panel.tabs) {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = t.title; b.dataset.id = t.id; b.id = `tab-${t.id}`;
    b.setAttribute("role", "tab");
    b.setAttribute("aria-controls", "tab-body");
    const on = t.id === panel.current;
    b.setAttribute("aria-selected", on ? "true" : "false");
    b.tabIndex = on ? 0 : -1;
    $("tabs").appendChild(b);
  }
}

async function pickTab(id) {
  if (id === panel.current) return;
  if (panel.dirty && !(await confirmBox("Leave this tab without saving your changes?", { yes: "Leave" }))) return;
  panel.current = id; panel.dirty = false;
  drawTabs();
  $(`tab-${id}`).focus();
  $("tab-body").textContent = "Loading…";
  await loadPanel();
}
$("tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) pickTab(b.dataset.id); });
$("tabs").addEventListener("keydown", (e) => {
  const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
  if (!step) return;
  e.preventDefault();
  const ids = panel.tabs.map((t) => t.id);
  pickTab(ids[(ids.indexOf(panel.current) + step + ids.length) % ids.length]);
});

// ------------------------------------------------------------------ one tab
function make(tag, cls, text) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text != null) el.textContent = text;
  return el;
}

function fieldRow(f) {
  const row = make("div", "field is-" + f.type), id = `f-${f.key}`;
  const label = make("label", "", f.label);
  label.htmlFor = id;
  let input;
  if (f.type === "switch") {
    input = make("input", "switch"); input.type = "checkbox"; input.checked = !!f.value;
  } else if (f.type === "select") {
    input = make("select", "field-input");
    for (const o of f.options) { const opt = make("option", "", o.label); opt.value = o.value; input.appendChild(opt); }
    input.value = f.value;
  } else if (f.type === "textarea") {
    input = make("textarea", "field-input"); input.rows = f.rows || 4; input.value = f.value || "";
    if (f.max) input.maxLength = f.max;
  } else if (f.type === "file") {
    input = make("input", "field-input"); input.type = "file"; input.accept = f.accept || "";
  } else {
    input = make("input", "field-input"); input.type = f.type === "secret" ? "password" : "text";
    input.value = f.value || ""; input.autocomplete = "off"; input.spellcheck = false;
    if (f.placeholder) input.placeholder = f.placeholder;
  }
  input.id = id; input.dataset.key = f.key; input.disabled = !!f.disabled;
  const error = make("div", "field-error"); error.id = `${id}-error`; error.hidden = true;
  const notes = [error.id];
  const text = make("div", "field-text");
  text.appendChild(label);
  if (f.help) { const help = make("small", "", f.help); help.id = `${id}-help`; text.appendChild(help); notes.push(help.id); }
  input.setAttribute("aria-describedby", notes.join(" "));
  if (f.type === "file") input.addEventListener("change", () => sendFile(input, f));
  else if (!f.transient) input.addEventListener(f.type === "switch" || f.type === "select" ? "change" : "input", () => { panel.dirty = true; });
  row.append(text, input, error);
  return row;
}

async function sendFile(input, f) {
  const file = input.files[0];
  if (!file) return;
  await act({ name: f.key }, { content: await file.text() });
  input.value = "";
}

function values(keys) {
  const out = {};
  $("tab-body").querySelectorAll("[data-key]").forEach((el) => {
    if (el.type === "file" || (keys && !keys.includes(el.dataset.key))) return;
    out[el.dataset.key] = el.type === "checkbox" ? el.checked : el.value;
  });
  return out;
}

function say(text, bad) {
  const el = $("tab-message");
  if (!el) return;
  el.textContent = text || ""; el.classList.toggle("bad", !!bad);
}

function drawTab() {
  const tab = panel.tab, body = $("tab-body");
  if (!tab) return;
  panel.current = tab.id;
  panel.dirty = false;
  body.innerHTML = "";
  body.setAttribute("aria-labelledby", `tab-${tab.id}`);
  body.append(make("h3", "", tab.title));
  if (tab.hint) body.append(make("p", "tab-hint", tab.hint));
  if (tab.status) body.append(make("p", "tab-status", tab.status));
  if (tab.id === "profile") body.append(photoRow(tab));
  if (tab.window) body.append(themeRow());
  tab.fields.forEach((f) => body.append(fieldRow(f)));
  if (tab.window) body.append(...windowRows());
  const actions = make("div", "tab-actions");
  if (!tab.nosave && tab.fields.length) {
    const save = make("button", "btn btn-primary", "Save");
    save.type = "button"; save.addEventListener("click", () => saveTab(tab));
    actions.append(save);
  }
  for (const a of tab.actions) {
    const b = make("button", "btn " + (a.danger ? "btn-danger" : a.primary ? "btn-primary" : "btn-soft"), a.label);
    b.type = "button"; b.addEventListener("click", () => act(a));
    actions.append(b);
  }
  if (actions.children.length) body.append(actions);
  const message = make("div", "tab-message"); message.id = "tab-message"; message.setAttribute("role", "status");
  body.append(message);
  if (tab.actions.some((a) => a.job)) body.append(jobBox());
  if (tab.items) { const list = make("div", "items"); list.id = "items"; body.append(list); drawItems(tab.items, tab.id); }
  body.scrollTop = 0;
}

async function saveTab(tab) {
  $("tab-body").querySelectorAll(".field-error").forEach((e) => { e.hidden = true; });
  $("tab-body").querySelectorAll("[aria-invalid]").forEach((e) => e.removeAttribute("aria-invalid"));
  say("Saving…");
  try {
    const r = await api("POST", "/api/panel/save", { tab: tab.id, values: values() });
    panel.dirty = false;
    if (r.restart) $("restart").hidden = false;
    await loadPanel();
    say("Saved.");
  } catch (err) {
    const errors = (err.data && err.data.errors) || { "": err.message };
    let first = null;
    for (const [key, text] of Object.entries(errors)) {
      const input = $(`f-${key}`);
      if (!input) { say(text, true); continue; }
      const box = $(`f-${key}-error`);
      box.textContent = text; box.hidden = false;
      input.setAttribute("aria-invalid", "true");
      first = first || input;
    }
    if (first) { say("Please fix the marked field.", true); first.focus(); }
  }
}

// ------------------------------------------------------------------ buttons
async function act(a, extra) {
  if (a.confirm && !(await confirmBox(a.confirm, { yes: a.label, type: a.type_to_confirm || "" }))) return;
  const args = { ...(a.fields ? values(a.fields) : {}), ...(a.args || {}), ...(extra || {}) };
  if (a.type_to_confirm) args.confirm = a.type_to_confirm;
  say("One moment…");
  let r;
  try { r = await api("POST", "/api/panel/action", { name: a.name, args }); }
  catch (err) { say(err.message, true); return; }
  if (r.refresh) await loadPanel();
  if (r.values) for (const [key, value] of Object.entries(r.values)) { const el = $(`f-${key}`); if (el) { el.value = value; panel.dirty = true; } }
  if (r.items && $("items")) drawItems(r.items, panel.current);
  if (r.job) { panel.job = { name: r.job, text: "Starting…", progress: null }; drawJob(); say(""); return; }
  if (r.restarting) { $("restart").hidden = true; panel.dirty = false; closeDialog($("settings")); toast(r.message, 6000); return; }
  say(r.error || r.message, !!r.error);
}

// lists: what Jarvis learned, your words, the system check
function drawItems(items, tab) {
  const list = $("items");
  list.innerHTML = "";
  const labels = { delete: "Delete", pin: "Pin", edit: "Edit", fix: "Fix" };
  for (const item of items) {
    const row = make("div", "item" + (item.pinned ? " pinned" : ""));
    row.append(make("span", "tag " + String(item.tag).toLowerCase(), item.tag), make("span", "item-text", item.text));
    for (const what of item.actions || []) {
      const label = what === "fix" ? item.fix : what === "pin" && item.pinned ? "Unpin" : labels[what];
      const b = make("button", "btn btn-ghost small", label);
      b.type = "button"; b.setAttribute("aria-label", `${label}: ${item.text}`);
      b.addEventListener("click", () => itemAct(tab, item, what, row));
      row.append(b);
    }
    list.append(row);
  }
}

function itemAct(tab, item, what, row) {
  if (tab === "check") return act({ name: "check_fix" }, { id: item.id });
  if (what !== "edit") return act({ name: tab === "words" ? "word_delete" : "learn_item" }, { id: item.id, what });
  const box = make("input", "field-input");
  box.value = item.text; box.setAttribute("aria-label", "New wording");
  const save = make("button", "btn btn-primary small", "Save");
  save.type = "button";
  const done = () => act({ name: "learn_item" }, { id: item.id, what: "edit", text: box.value });
  save.addEventListener("click", done);
  box.addEventListener("keydown", (e) => { if (e.key === "Enter") done(); });
  row.replaceChildren(box, save);
  box.focus();
}

// ------------------------------------------------------------------ long jobs (training, downloads)
function jobBox() {
  const box = make("div", "job"); box.id = "job"; box.hidden = true;
  const text = make("div", "job-text"); text.id = "job-text"; text.setAttribute("role", "status");
  const bar = make("progress"); bar.id = "job-bar"; bar.max = 1; bar.setAttribute("aria-label", "Progress");
  const stop = make("button", "btn btn-soft", "Stop"); stop.id = "job-stop"; stop.type = "button";
  stop.addEventListener("click", () => act({ name: "stop_job" }));
  box.append(text, bar, stop);
  setTimeout(drawJob);
  return box;
}

function drawJob() {
  const box = $("job"), job = panel.job;
  if (!box) return;
  box.hidden = !job;
  if (!job) return;
  $("job-text").textContent = job.text;
  if (job.progress == null) $("job-bar").removeAttribute("value"); else $("job-bar").value = job.progress;
  $("job-bar").hidden = $("job-stop").hidden = !!job.done;
}

async function onJob(event) {
  panel.job = { ...(panel.job && panel.job.name === event.name && !panel.job.done ? panel.job : { progress: null }), name: event.name };
  if (event.text) panel.job.text = event.text;
  if (event.progress != null) panel.job.progress = event.progress;
  panel.job.done = !!event.done;
  if (event.done && !$("settings").hidden && !panel.dirty) await loadPanel();
  else if (event.done) toast(event.text, 6000);
  drawJob();
}

// ------------------------------------------------------------------ the profile photo, the theme, chats and files
function photoRow(tab) {
  const row = make("div", "photo-row"), img = make("img"), pick = make("input"), choose = make("button", "btn btn-soft", "Choose a photo");
  img.alt = "Your photo";
  img.hidden = !tab.photo;
  if (tab.photo) img.src = `/api/panel/photo?t=${encodeURIComponent(TOKEN)}&n=${Date.now()}`;
  pick.type = "file"; pick.accept = ".png,.jpg,.jpeg,.webp"; pick.hidden = true;
  choose.type = "button"; choose.addEventListener("click", () => pick.click());
  pick.addEventListener("change", async () => {
    if (!pick.files[0]) return;
    try { await api("POST", "/api/panel/photo", pick.files[0], { "Content-Type": "application/octet-stream" }); tab.photo = true; row.replaceWith(photoRow(tab)); }
    catch (err) { say(err.message, true); }
  });
  row.append(img, choose, pick);
  if (tab.photo) {
    const remove = make("button", "btn btn-ghost", "Remove");
    remove.type = "button";
    remove.addEventListener("click", async () => {
      try { await api("DELETE", "/api/panel/photo"); tab.photo = false; row.replaceWith(photoRow(tab)); } catch (err) { say(err.message, true); }
    });
    row.append(remove);
  }
  return row;
}

function themeRow() {
  const row = make("div", "field is-select"), text = make("div", "field-text"), label = make("label", "", "Theme"), pick = make("select", "field-input");
  pick.id = "theme"; label.htmlFor = "theme";
  for (const [value, name] of [["system", "Same as Windows"], ["light", "Light"], ["dark", "Dark"]]) {
    const o = make("option", "", name); o.value = value; pick.append(o);
  }
  pick.value = themeChoice();
  pick.addEventListener("change", () => setTheme(pick.value));  // applies at once
  text.append(label); row.append(text, pick);
  return row;
}

function windowRows() {
  const row = (title, note, label, run) => {
    const el = make("div", "field"), text = make("div", "field-text"), b = make("button", "btn btn-danger", label);
    b.type = "button"; b.addEventListener("click", run);
    text.append(make("b", "", title), make("small", "", note)); el.append(text, b);
    return el;
  };
  const keys = make("p", "tab-hint", `Keys: Ctrl+N new chat, Ctrl+K search, Esc stop, Enter send, Shift+Enter new line.${ui.settings.hotkey ? ` ${ui.settings.hotkey.split("+").map((k) => k[0].toUpperCase() + k.slice(1)).join("+")} opens this window from anywhere.` : ""}`);
  return [
    row("Uploaded files", "Photos and documents shared here (deleted after a week anyway)", "Delete all", async () => {
      if (!(await confirmBox("Delete every uploaded file from this laptop?"))) return;
      try { const r = await api("DELETE", "/api/uploads"); ui.pinned = []; renderPins(); setAbout(null); say(`Deleted ${r.deleted} file${r.deleted === 1 ? "" : "s"}.`); }
      catch (err) { say(err.message, true); }
    }),
    row("Chat history", "All past chats, and what he remembers of this conversation", "Clear", async () => {
      if (!(await confirmBox("Delete all past chats, and what Jarvis remembers of this conversation?"))) return;
      try { await api("DELETE", "/api/chats"); renderChat(null); loadChats(); say("History cleared."); }
      catch (err) { say(err.message, true); }
    }), keys];
}
