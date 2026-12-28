// The mic button (tap / hold / double-tap), voice chat with the orb, the webcam, and the quick-action chips.
"use strict";

// ------------------------------------------------------------------ the mic button
// tap: listen now. Held longer than HOLD_MS: talk while it's down. A second tap within DOUBLE_MS: voice chat.
const HOLD_MS = 260, DOUBLE_MS = 330;
const press = { timer: null, holding: false, lastTap: 0, down: false };

async function mic(action) {
  try { await api("POST", "/api/mic", action ? { action } : {}); return true; }
  catch (err) { toast(err.status === 409 ? "No microphone is connected. Type instead." : err.message); return false; }
}

function pressDown() {
  if (press.down || $("mic").disabled) return;
  press.down = true;
  press.timer = setTimeout(() => {
    press.holding = true;
    $("mic").classList.add("held");
    mic("hold");
  }, HOLD_MS);
}

function pressUp(cancelled) {
  if (!press.down) return;
  press.down = false;
  clearTimeout(press.timer);
  if (press.holding) {
    press.holding = false; press.lastTap = 0;
    $("mic").classList.remove("held");
    mic("release");
    return;
  }
  if (cancelled) return;
  const now = performance.now();
  if (now - press.lastTap < DOUBLE_MS) { press.lastTap = 0; startTalk(); }
  else { press.lastTap = now; mic(); }  // listening starts at once: a second tap turns it into voice chat
}

$("mic").addEventListener("pointerdown", (e) => { if (e.button === 0) { $("mic").setPointerCapture(e.pointerId); pressDown(); } });
$("mic").addEventListener("pointerup", () => pressUp(false));
$("mic").addEventListener("pointercancel", () => pressUp(true));
$("mic").addEventListener("contextmenu", (e) => e.preventDefault());  // a long press on a touch screen
$("mic").addEventListener("keydown", (e) => { if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); pressDown(); } });
$("mic").addEventListener("keyup", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); pressUp(false); } });
$("mic").addEventListener("click", (e) => { if (e.detail === 0 && !press.down && performance.now() - press.lastTap > 500) mic(); });  // screen readers
$("mic").addEventListener("blur", () => pressUp(true));
window.addEventListener("blur", () => pressUp(true));  // never left recording because the window lost the mouse

// ------------------------------------------------------------------ voice chat
async function startTalk() { if (await mic("voice_chat")) showTalk(true); }
async function endTalk() { showTalk(false); await mic("end"); }

function showTalk(on) {
  if (on === !$("talk").hidden) return;
  if (on) {
    $("talk-you").textContent = $("talk-him").textContent = "";
    openDialog($("talk"), $("talk-end"));
  } else closeDialog($("talk"));
}
$("talk-end").addEventListener("click", endTalk);

function talkHeard(text, final) {
  $("talk-you").textContent = text;
  $("talk-you").classList.toggle("partial", !final);
  if (final) $("talk-him").textContent = "";
}
function talkSaid(event) {
  if ($("talk").hidden) return;
  $("talk-him").textContent = event.md ? "It's in the chat." : event.text;
}

function setLevel(value) {  // 0..1: how loud you are, for the orbs
  for (const id of ["orb", "mini-orb"]) $(id).style.setProperty("--level", value);
}

// ------------------------------------------------------------------ the webcam (Windows asks for permission first)
let stream = null;

async function openCamera() {
  $("shoot-text").textContent = "Waiting for the camera…";
  $("shoot-text").hidden = false;
  $("shoot-take").disabled = true;
  openDialog($("shoot"), $("shoot-cancel"));
  try {
    const found = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false });
    if ($("shoot").hidden) { found.getTracks().forEach((t) => t.stop()); return; }  // cancelled while it was asking
    stream = found;
    $("video").srcObject = stream;
    await $("video").play();
    $("shoot-text").hidden = true;
    $("shoot-take").disabled = false;
    $("shoot-take").focus();
  } catch (err) {
    $("shoot-text").textContent = err.name === "NotAllowedError" ? "The camera isn't allowed. Allow it for this window, or in Windows Settings > Privacy > Camera."
      : err.name === "NotFoundError" ? "No camera found." : "The camera is busy in another app.";
  }
}

function closeCamera() {
  if (stream) stream.getTracks().forEach((t) => t.stop());  // the camera light goes off
  stream = null;
  $("video").srcObject = null;
  closeDialog($("shoot"));
}

$("camera").addEventListener("click", openCamera);
$("shoot-cancel").addEventListener("click", closeCamera);
$("shoot-take").addEventListener("click", () => {
  const video = $("video"), canvas = document.createElement("canvas");
  canvas.width = video.videoWidth; canvas.height = video.videoHeight;
  canvas.getContext("2d").drawImage(video, 0, 0);
  canvas.toBlob((blob) => {
    closeCamera();
    if (blob) uploadAll([new File([blob], `photo-${stamp()}.jpg`, { type: "image/jpeg" })]);
  }, "image/jpeg", 0.9);
});

// ------------------------------------------------------------------ quick actions
const pop = { items: [], from: null };

function closePop(refocus) {
  if ($("pop").hidden) return;
  $("pop").hidden = true;
  if (pop.from) { pop.from.setAttribute("aria-expanded", "false"); if (refocus) pop.from.focus(); }
  pop.from = null;
}

function drawPop() {
  const words = $("pop-search").value.trim().toLowerCase(), list = $("pop-list");
  const found = pop.items.filter((i) => i.label.toLowerCase().includes(words)).slice(0, 80);
  list.innerHTML = found.length ? "" : '<div class="none">Nothing like that</div>';
  for (const item of found) {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = item.label; b.dataset.say = item.say;
    list.appendChild(b);
  }
}

async function openPop(chip) {
  const again = pop.from === chip;
  closePop(false);
  if (again) return;
  pop.from = chip;
  chip.setAttribute("aria-expanded", "true");
  $("pop-search").value = "";
  pop.items = [];
  $("pop-list").innerHTML = '<div class="none">One moment…</div>';
  $("pop").hidden = false;
  $("pop-search").focus();
  try {
    if (chip.dataset.pop === "apps") pop.items = (await api("GET", "/api/apps")).apps.map((name) => ({ label: name, say: `open ${name}` }));
    else pop.items = [...(await api("GET", "/api/characters")).characters, { label: "Back to normal", say: "normal ho ja" }];
    if (pop.from === chip) drawPop();
  } catch (err) { closePop(true); toast(err.message); }
}

$("pop-search").addEventListener("input", drawPop);
$("pop-search").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); $("pop-list").querySelector("button")?.click(); }
  if (e.key === "ArrowDown") { e.preventDefault(); $("pop-list").querySelector("button")?.focus(); }
});
$("pop-list").addEventListener("keydown", (e) => {
  const step = { ArrowDown: "nextElementSibling", ArrowUp: "previousElementSibling" }[e.key];
  if (!step) return;
  e.preventDefault();
  (document.activeElement[step] || $("pop-search")).focus();
});
$("pop-list").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { closePop(false); send(b.dataset.say); $("input").focus(); } });
document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#pop, [data-pop]")) closePop(false); });

$("quick").addEventListener("click", async (e) => {
  const chip = e.target.closest(".chip");
  if (!chip) return;
  if (chip.dataset.pop) return openPop(chip);
  if (chip.dataset.say) return send(chip.dataset.say);
  if (chip.dataset.toggle === "language") return saveSetting("language", ui.settings.language === "english" ? "hinglish" : "english");
  if (chip.dataset.toggle === "personality") return saveSetting("personality", ui.settings.personality === "friend" ? "professional" : "friend");
  try { await api("POST", "/api/run", { text: chip.dataset.voice }); }  // needs the microphone: the voice loop runs it
  catch (err) { toast(err.message); }
});
function quickFade() {  // the last chips fade out while there are more to the right
  const row = $("quick");
  row.classList.toggle("more", row.scrollLeft + row.clientWidth < row.scrollWidth - 4);
}
$("quick").addEventListener("scroll", quickFade, { passive: true });
new ResizeObserver(quickFade).observe($("quick"));
$("quick").addEventListener("wheel", (e) => {
  if (!e.deltaX && e.deltaY) { $("quick").scrollLeft += e.deltaY; e.preventDefault(); }  // a mouse wheel scrolls the chips
}, { passive: false });
