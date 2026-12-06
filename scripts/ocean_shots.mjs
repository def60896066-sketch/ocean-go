// Drives the workbench in a headless Chrome for a check: opens pages, waits, can click and type, captures screenshots,
// and collects every console error, uncaught exception and failed request. Nothing here calls a model: use a sandbox
// (scripts/serve_sandbox.py) and ?replay=<run id> to look at saved runs.
//
//   node scripts/ocean_shots.mjs job.json
//
// job.json:
//   { "base": "http://127.0.0.1:8191/", "out": "build/shots", "width": 1440, "height": 900, "mobile": false,
//     "pages": [
//       { "name": "listing", "hash": "#/listing?replay=<run id>", "wait": "#r-checks .chk", "timeout": 40,
//         "full": true, "eval": "document.querySelector('.result-title')?.textContent",
//         "steps": [ { "click": "#copy-edit" }, { "wait": "textarea.edit" }, { "type": ["textarea.edit", "改一句"] }, { "waitText": ["#r-status", "改好了"] },
//                    { "eval": "..." }, { "shot": "edited" }, { "sleep": 500 } ] } ] }
// `wait` is a selector (any match) or a number of milliseconds. `steps` run after the wait, in order. Each page ends
// with <name>.png (viewport) and, with "full": true, <name>-full.png; a step's "shot" adds <name>-<shot>.png.
// The report goes to <out>/report.json; stdout stays ASCII.
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";

const jobPath = process.argv[2];
if (!jobPath) { console.error("usage: node scripts/ocean_shots.mjs job.json"); process.exit(2); }
const job = JSON.parse(readFileSync(jobPath, "utf8"));
const out = resolve(job.out || "build/shots");  // relative to the project, like the paths in the job
mkdirSync(out, { recursive: true });
const width = job.width || 1440, height = job.height || 900;
const chromePath = [process.env.CHROME_PATH, "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome"].find((candidate) => candidate && exists(candidate));
if (!chromePath) { console.error("Chrome not found; set CHROME_PATH"); process.exit(2); }
function exists(path) { try { return !!statSync(path); } catch { return false; } }

const sleep = (ms) => new Promise((resolveWait) => setTimeout(resolveWait, ms));
const port = 9400 + Math.floor(Math.random() * 400);
const profile = mkdtempSync(join(tmpdir(), "ocean-shots-"));
const chrome = spawn(chromePath, ["--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, `--window-size=${width},${Math.min(height, 2160)}`, "about:blank"], { stdio: "ignore" });
const report = { pages: [], errors: 0 };
let socket;
let evaluate = async () => undefined;  // bound to the page once DevTools is connected
let count = async () => 0;
let shot = async () => {};
try {
  let page = null;
  for (let attempt = 0; attempt < 80 && !page; attempt++) {
    await sleep(250);
    try { page = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json(); } catch { /* Chrome is still starting */ }
  }
  if (!page) throw new Error("Chrome did not open the debugging port in time");
  socket = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolveOpen, reject) => { socket.onopen = resolveOpen; socket.onerror = () => reject(new Error("DevTools connection failed")); });
  let nextId = 0;
  const pending = new Map();
  const events = [];
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const { resolve: done, reject } = pending.get(message.id);
      pending.delete(message.id);
      message.error ? reject(new Error(message.error.message)) : done(message.result);
      return;
    }
    if (message.method === "Runtime.exceptionThrown") events.push({ kind: "exception", text: message.params.exceptionDetails?.exception?.description || message.params.exceptionDetails?.text });
    if (message.method === "Runtime.consoleAPICalled" && ["error", "warning"].includes(message.params.type)) {
      events.push({ kind: "console." + message.params.type, text: message.params.args.map((arg) => arg.value ?? arg.description ?? "").join(" ").slice(0, 600) });
    }
    if (message.method === "Network.loadingFailed") events.push({ kind: "request-failed", text: `${message.params.errorText} ${message.params.requestId}` });
    if (message.method === "Network.responseReceived" && message.params.response.status >= 400) {
      events.push({ kind: "http-" + message.params.response.status, text: message.params.response.url.slice(0, 300) });
    }
  };
  const send = (method, params = {}) => new Promise((done, reject) => { const id = ++nextId; pending.set(id, { resolve: done, reject }); socket.send(JSON.stringify({ id, method, params })); });
  evaluate = async (expression) => {
    const result = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  };
  count = (selector) => evaluate(`document.querySelectorAll(${JSON.stringify(selector)}).length`);
  shot = async (file, full) => {
    const params = { format: "png" };
    if (full) params.captureBeyondViewport = true;
    const captured = await send("Page.captureScreenshot", params);
    writeFileSync(file, Buffer.from(captured.data, "base64"));
  };
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Network.enable");
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: !!job.mobile });
  if (job.mobile) await send("Emulation.setTouchEmulationEnabled", { enabled: true });

  for (const spec of job.pages || []) {
    const entry = { name: spec.name, url: (job.base || "") + (spec.hash || spec.url || ""), problems: [] };
    events.length = 0;
    try {
      // 只变地址栏 # 后面的部分不算一次打开：先离开，保证每一页都是从头加载
      await send("Page.navigate", { url: "about:blank" });
      await sleep(120);
      await send("Page.navigate", { url: entry.url });
      await waitFor(spec.wait ?? 1200, spec.timeout ?? 40);
      await sleep(spec.settle ?? 700);
      if (spec.eval) entry.eval = await evaluate(spec.eval);
      if (spec.shot !== false) await shot(join(out, `${spec.name}.png`), false);
      if (spec.full) await shot(join(out, `${spec.name}-full.png`), true);
      for (const [index, step] of (spec.steps || []).entries()) {
        if (step.click) await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(step.click)}); if (!el) throw new Error("no element " + ${JSON.stringify(step.click)}); el.click(); return true; })()`);
        if (step.type) await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(step.type[0])}); if (!el) throw new Error("no element " + ${JSON.stringify(step.type[0])}); el.focus(); el.value = ${JSON.stringify(step.type[1])}; el.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
        if (step.eval) { const value = await evaluate(step.eval); if (value !== undefined) (entry.steps ||= []).push({ step: index, value }); }
        if (step.wait) await waitFor(step.wait, step.timeout ?? 40);
        if (step.waitText) await waitText(step.waitText[0], step.waitText[1], step.timeout ?? 60);
        if (step.sleep) await sleep(step.sleep);
        if (step.shot) await shot(join(out, `${spec.name}-${step.shot}.png`), !!step.full);
      }
    } catch (error) { entry.problems.push(String(error.message).slice(0, 500)); }
    entry.events = events.splice(0).filter((event) => !/favicon/.test(event.text || ""));
    report.errors += entry.problems.length + entry.events.filter((event) => event.kind !== "console.warning").length;
    report.pages.push(entry);
    console.log(`${entry.name}: ${entry.problems.length ? "PROBLEM " + entry.problems[0] : "ok"} | events ${entry.events.length}${entry.eval !== undefined ? " | eval " + JSON.stringify(entry.eval).slice(0, 300) : ""}`);
    for (const event of entry.events) console.log(`  [${event.kind}] ${JSON.stringify(event.text).slice(0, 400)}`);
  }
  writeFileSync(join(out, "report.json"), JSON.stringify(report, null, 1));
  console.log(`errors: ${report.errors} -> ${join(out, "report.json")}`);
} finally {
  try { socket?.close(); } catch { /* already closed */ }
  chrome.kill();
  await sleep(500);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* Windows may still hold a file; the OS cleans it later */ }
}

// a step's "waitText": [selector, text] — waits until that element exists and its text contains the string
async function waitText(selector, text, timeoutSeconds) {
  const deadline = Date.now() + timeoutSeconds * 1000;
  for (;;) {
    const seen = await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); return !!el && el.textContent.includes(${JSON.stringify(text)}); })()`).catch(() => false);
    if (seen) return;
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${selector} to say ${text}`);
    await sleep(250);
  }
}

async function waitFor(selector, timeoutSeconds) {
  if (typeof selector === "number") { await sleep(selector); return; }
  const deadline = Date.now() + timeoutSeconds * 1000;
  await sleep(600);  // a cold headless Chrome answers undefined to its first evaluates; give it a moment first
  for (;;) {
    const seen = await count(selector).catch(() => 0);
    if (seen > 0) return;
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${selector}`);
    await sleep(250);
  }
}
