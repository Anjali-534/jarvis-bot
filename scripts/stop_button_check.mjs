// Drives scripts/demo_window.py's page with Playwright: export default async (page) => result.
// Screenshots go to the folder in SHOTS, if set.
export default async function run(page) {
  const out = { errors: [], checks: {} }, T = { timeout: 25000 };
  const shot = async (name) => process.env.SHOTS && page.screenshot({ path: `${process.env.SHOTS}/${name}.png` });
  page.on("pageerror", (e) => out.errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && out.errors.push(m.text()));
  const look = () => page.evaluate(() => ({
    input: !document.querySelector("#input").disabled, mic: !document.querySelector("#mic").disabled,
    button: document.querySelector("#send").getAttribute("aria-label"), enabled: !document.querySelector("#send").disabled,
    headerStop: !document.querySelector("#stop").hidden, status: document.querySelector("#status").innerText.trim(),
    mine: [...document.querySelectorAll(".msg.me .bubble")].map((b) => b.innerText.trim()),
    his: [...document.querySelectorAll(".msg.him .bubble")].map((b) => b.innerText.trim()),
  }));
  const last = () => page.evaluate(() => { const m = [...document.querySelectorAll(".msg")].pop(); return m ? m.innerText : ""; });
  const until = async (check) => { for (let i = 0; i < 250; i++) { if (check(await last())) return; await page.waitForTimeout(100); } throw new Error("the last message is: " + await last()); };
  const busy = () => until((text) => /number 2/.test(text) && !/stopped/.test(text));  // answering the newest message
  const stopped = (n) => page.waitForFunction((n) => document.querySelectorAll(".msg .stopped").length === n, n, T);
  const quick = () => until((text) => /quick answer/.test(text));
  const say = async (text) => { await page.fill("#input", text); await page.keyboard.press("Enter"); };
  let step = "start";
  try {
    await page.setViewportSize({ width: 1100, height: 760 });
    await page.waitForSelector("#quick .chip", T);
    // the page's own clock: a frozen window shows up as a long gap
    await page.evaluate(() => { window.gap = 0; let last = performance.now(); setInterval(() => { const n = performance.now(); window.gap = Math.max(window.gap, n - last); last = n; }, 50); });

    step = "stop button"; await say("tell me a long story about rivers"); await busy();
    out.busy = await look(); await shot("busy");
    let t = Date.now(); await page.click("#send"); await stopped(1);
    out.stopMs = Date.now() - t; out.afterStop = await look(); await shot("stopped");
    await page.waitForFunction(() => document.querySelector("#status").innerText.trim() !== "Stopped", null, T);

    step = "ask something else at once"; await say("say something nice about mondays"); await quick(); out.next = await look();

    step = "esc"; await say("another long story about trains"); await busy();
    await page.keyboard.press("Escape"); await stopped(2);

    step = "send while busy"; await say("a long story about ships"); await busy();
    await page.fill("#input", "something nice about tuesdays"); out.typedWhileBusy = await look(); await shot("typed-while-busy");
    await page.keyboard.press("Enter"); await stopped(3); await quick(); out.afterNew = await look();

    step = "mic while busy"; await say("a long story about birds"); await busy();
    await page.click("#mic"); await stopped(4);
    await page.waitForFunction(() => /what time is it/.test([...document.querySelectorAll(".msg.me .bubble")].pop().innerText), null, T);
    await page.waitForTimeout(1500);

    step = "edit"; const before = await look();
    await say("nice things about wednessday"); await quick(); await page.waitForTimeout(600);
    const mine = page.locator(".msg.me").last();
    await mine.hover(); await mine.locator(".act.edit").click(); await shot("editing");
    out.editFilled = await page.inputValue("#input");
    await page.fill("#input", "nice things about wednesday"); await page.keyboard.press("Enter");
    await page.waitForFunction(() => { const m = [...document.querySelectorAll(".msg.me .bubble")]; return /wednesday/.test(m.pop().innerText) && !m.some((b) => /wednessday/.test(b.innerText)); }, null, T);
    await quick(); await page.waitForTimeout(600); const after = await look();
    out.checks.editReplaced = after.mine.length === before.mine.length + 1 && after.his.length === before.his.length + 1;

    step = "regenerate"; await page.locator(".msg.him").last().hover();
    await page.locator('.msg.him .act[data-act="again"]:visible').last().click(); await page.waitForTimeout(500); await quick();
    await page.waitForTimeout(500); const again = await look();
    out.checks.regenerated = again.his.length === after.his.length && again.mine.length === after.mine.length;

    out.longestGapMs = await page.evaluate(() => Math.round(window.gap));
    step = "reload"; await page.reload(); await page.waitForSelector(".msg.him", T); await page.waitForTimeout(500);
    out.checks.stillMarked = await page.evaluate(() => document.querySelectorAll(".msg .stopped").length) === 4;
    await shot("reloaded");
    const c = out.checks; c.neverFroze = out.longestGapMs < 1000;
    c.enabledWhileBusy = out.busy.input && out.busy.mic; c.stopShown = out.busy.button === "Stop" && out.busy.enabled;
    c.oneStop = !out.busy.headerStop && out.typedWhileBusy.headerStop && out.typedWhileBusy.button === "Send";
    c.saidStopped = out.afterStop.status === "Stopped"; c.editFilled = out.editFilled === "nice things about wednessday";
  } catch (e) { out.failedAt = step; out.why = String(e).slice(0, 500); out.now = await look(); await shot("fail"); }
  return out;
}
