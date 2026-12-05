// Replay a saved agent run on the workbench page and capture what each state looks like, without calling a model or Zhihu.
//
//   node scripts/page_replay.mjs <url> <run.json> <out-prefix> [--run] [--delay 1500] [--width 1440] [--height 900]
//                                      [--views insight,mismatch,...] [--drawer] [--live] [--no-llm] [--eval "<js>"]
//
// The trace's events take the place of POST /api/agent/stream, one every --delay ms (the delay sits before each tool_end,
// so a tool is "running" for that long); the final event is rebuilt from the trace. With --live the real agent answers
// instead, and --no-llm unticks the model box first. Captures <prefix>-idle.png before the run, <prefix>-running.png once
// three tool steps have started, <prefix>-done.png (viewport) and <prefix>-done-full.png after the report, one
// <prefix>-view-<name>.png (and -full) per extra view, and <prefix>-extra.png after --eval ran. Console errors, failed
// requests and a few layout facts go to <prefix>-report.json; stdout stays ASCII.
//
// Starts Chrome with its own temporary profile on a random debugging port and drives it over the DevTools protocol
// (Node 22 or newer: the built-in WebSocket). It never touches a browser you have open.
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [url, runPath, out, ...rest] = process.argv.slice(2);
const option = (name, fallback) => (rest.includes(name) ? rest[rest.indexOf(name) + 1] : fallback);
const flag = (name) => rest.includes(name);
if (!url || !runPath || !out) {
  console.error("usage: node scripts/page_replay.mjs <url> <run.json> <out-prefix> [--run] [--delay ms] [--width n] [--height n] [--views a,b] [--drawer]");
  process.exit(2);
}
const delay = Number(option("--delay", 1500));
const width = Number(option("--width", 1440));
const height = Number(option("--height", 900));
const views = (option("--views", "")).split(",").filter(Boolean);
const evalLast = option("--eval", "");
const chromePath = [
  process.env.CHROME_PATH,
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
].find((candidate) => candidate && exists(candidate));
if (!chromePath) {
  console.error("Chrome not found; set CHROME_PATH");
  process.exit(2);
}

function exists(path) {
  try { return !!statSync(path); } catch { return false; }
}

const trace = JSON.parse(readFileSync(runPath, "utf8"));
const events = trace.events.map((event) => JSON.stringify(event));
// _save() runs before the final event is emitted, so a trace on disk never contains it: rebuild it the way runner.py does.
events.push(JSON.stringify({ type: "final", t: trace.seconds, run_id: trace.run_id, report: trace.report, validation: trace.validation,
  evidence: trace.evidence, stats: trace.stats, seconds: trace.seconds, views: trace.views, task: trace.task }));

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const port = 9400 + Math.floor(Math.random() * 400);
const profile = mkdtempSync(join(tmpdir(), "zcode-chrome-replay-"));
const chrome = spawn(chromePath, ["--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, `--window-size=${width},${height}`, "about:blank"], { stdio: "ignore" });

const facts = { url, run_id: trace.run_id, scenario: trace.task && trace.task.scenario, errors: [], warnings: [], failed_requests: [], shots: [], layout: {} };
const LAYOUT = `(() => {
    const box = (selector) => ${"document.querySelector(selector)"};
    const r = (el) => { if (!el) return null; const b = el.getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)]; };
    const img = document.querySelector(".hero-img");
    const imageBox = img ? (() => { const b = img.getBoundingClientRect(); const scale = Math.min(b.width / 1648, b.height / 954); return [Math.round(b.left + (b.width - 1648 * scale) / 2), Math.round(b.top + (b.height - 954 * scale) / 2), Math.round(1648 * scale), Math.round(954 * scale)]; })() : null;
    return {
      body: document.body.className,
      viewport: [document.documentElement.clientWidth, document.documentElement.clientHeight],
      page: [document.documentElement.scrollWidth, document.documentElement.scrollHeight],
      hero: r(box(".hero")), image: imageBox, heroParent: img ? img.parentElement.parentElement.className : null,
      hotspots: [...document.querySelectorAll(".hotspot")].map((h) => [h.dataset.node || h.dataset.scenario, h.className.split(" ").filter((c) => ["done", "active", "degraded", "skipped", "error", "on"].includes(c)).join("+"), ...r(h)]),
      canvas: r(box(".canvas-col")), inspector: r(box(".inspector")), ask: r(box("#ask")), readout: r(box("#readout")), steps: r(box("#agent-steps")), audit: r(box("#agent-audit")),
      report: r(box("#agent-report")), sections: document.querySelectorAll("#agent-report .report-section").length, cites: document.querySelectorAll("#agent-report .cite").length,
      readoutText: (box("#readout") || {}).innerText || "",
      stepStates: [...document.querySelectorAll("#agent-steps .step[data-tool]")].map((s) => s.dataset.tool + ":" + s.className.replace("step", "").trim().replace(/\\s+/g, "+")),
      stageChips: [...document.querySelectorAll(".stage")].map((c) => c.dataset.stage + ":" + (c.className.split(" ")[1] || "-")),
      peek: (box(".ask-peek") || {}).innerText || "",
      drawer: r(box("#drawer")),
    };
  })()`;

let socket;
try {
  let page;
  for (let attempt = 0; attempt < 80 && !page; attempt++) {
    await sleep(250);
    try {
      page = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json();
    } catch { /* Chrome is still starting */ }
  }
  if (!page) throw new Error("Chrome did not open the debugging port in time");
  socket = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = () => reject(new Error("DevTools connection failed")); });
  let nextId = 0;
  const pending = new Map();
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const { resolve, reject } = pending.get(message.id);
      pending.delete(message.id);
      message.error ? reject(new Error(message.error.message)) : resolve(message.result);
      return;
    }
    const p = message.params || {};
    if (message.method === "Runtime.exceptionThrown") facts.errors.push(p.exceptionDetails.exception?.description || p.exceptionDetails.text);
    if (message.method === "Runtime.consoleAPICalled" && ["error", "warning"].includes(p.type)) facts[p.type === "error" ? "errors" : "warnings"].push((p.args || []).map((a) => a.value ?? a.description ?? "").join(" "));
    if (message.method === "Log.entryAdded" && p.entry.level === "error") facts.failed_requests.push(`${p.entry.text} ${p.entry.url || ""}`.trim());
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++nextId;
    pending.set(id, { resolve, reject });
    socket.send(JSON.stringify({ id, method, params }));
  });
  const evaluate = async (expression) => {
    const result = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  };
  const count = (selector) => evaluate(`document.querySelectorAll(${JSON.stringify(selector)}).length`);
  const waitFor = async (expression, timeoutSeconds = 60) => {
    const deadline = Date.now() + timeoutSeconds * 1000;
    while (!(await evaluate(expression))) {
      if (Date.now() > deadline) throw new Error(`timed out waiting for ${expression}`);
      await sleep(200);
    }
  };
  // A full shot is cut at 2400px: the pages get long, and that is as far as a picture stays readable.
  const shot = async (name, full = false) => {
    const clip = full ? { x: 0, y: 0, width, height: Math.min(await evaluate("document.documentElement.scrollHeight"), 2400), scale: 1 } : undefined;
    const capture = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: full, ...(clip ? { clip } : {}) });
    const path = `${out}-${name}.png`;
    writeFileSync(path, Buffer.from(capture.data, "base64"));
    facts.shots.push(path);
  };

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Log.enable");
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  const untick = flag("--no-llm") ? `addEventListener("DOMContentLoaded", () => { const box = document.querySelector("#agent-llm"); if (box) box.checked = false; });` : "";  // before a deep link's own run starts
  const prelude = flag("--live") ? "" : `
    const EVENTS = ${JSON.stringify(events)}.map((line) => JSON.parse(line));
    const DELAY = ${delay};
    const realFetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const target = typeof input === "string" ? input : input.url;
      if (!target.includes("/api/agent/stream")) return realFetch(input, init);
      const encoder = new TextEncoder();
      let index = 0;
      const started = Date.now();  // the clock shows this replay, not the original run
      const stream = new ReadableStream({
        async pull(controller) {
          if (index >= EVENTS.length) { controller.close(); return; }
          const event = EVENTS[index++];
          await new Promise((resolve) => setTimeout(resolve, event.type === "tool_end" ? DELAY : DELAY / 4));
          event.t = Math.round((Date.now() - started) / 100) / 10;
          if (event.type === "final") event.seconds = event.t;
          controller.enqueue(encoder.encode(JSON.stringify(event) + "\\n"));
        },
      });
      return new Response(stream, { status: 200, headers: { "Content-Type": "application/x-ndjson" } });
    };`;
  if (prelude || untick) await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {${prelude}${untick}})();` });
  await send("Page.navigate", { url });  // through the protocol, so & in the page's own query string survives
  await waitFor(`document.querySelectorAll("#agent-scenarios button").length > 0`);
  await evaluate(`document.querySelector(".hero-img").decode().then(() => true)`);  // Chrome paints a large picture scanline by scanline
  await sleep(900);
  await shot("idle");
  facts.layout.idle = await evaluate(LAYOUT);

  if (flag("--run")) {
    if (flag("--no-llm")) await evaluate(`document.querySelector("#agent-llm").checked = false; true`);  // the rule planner and the template writer
    await evaluate(`document.querySelector("#agent-run").click(); true`);
    if (!(await count("#agent-report .report-section"))) {
      await waitFor(`document.querySelectorAll("#agent-steps .step[data-tool]").length >= 3`);
      await sleep(delay * 0.6);
      await shot("running");
      facts.layout.running = await evaluate(LAYOUT);
    }
    await waitFor(`document.querySelector("#agent-report .report-section") && document.querySelector("#readout .readout-grid .v")`, 90);
    await sleep(1200);
    await shot("done");
    await shot("done-full", true);
    facts.layout.done = await evaluate(LAYOUT);
    if (flag("--drawer") && (await count("#agent-report .report-section.summary .cite"))) {
      await evaluate(`document.querySelector("#agent-report .report-section.summary .cite").click(); true`);
      await sleep(700);
      await shot("drawer");
      facts.layout.drawer = await evaluate(LAYOUT);
    }
  }
  for (const view of views) {
    await evaluate(`document.querySelector("#drawer.open #drawer-close")?.click(); document.querySelector('#tabs button[data-view="${view}"]').click(); true`);
    await sleep(view === "content" ? 2500 : 1800);
    if (view === "distribution") await waitFor(`document.querySelector("#distribution-body")?.innerText.includes("发布前检查")`, 30);  // the plan asks Zhihu for questions: a paced call on a cold cache
    await shot(`view-${view}`);
    await shot(`view-${view}-full`, true);
  }
  if (evalLast) {  // a one-off expression to run last; its value goes to the report and an extra viewport shot follows
    facts.eval = await evaluate(evalLast);
    await sleep(600);
    await shot("extra");
  }
  writeFileSync(`${out}-report.json`, JSON.stringify(facts, null, 1));
  console.log(`scenario ${facts.scenario}; shots ${facts.shots.length}; errors ${facts.errors.length}; warnings ${facts.warnings.length}; failed requests ${facts.failed_requests.length}`);
  console.log(`layout states ${Object.keys(facts.layout).join(",")}; details in <out-prefix>-report.json`);
} finally {
  try { socket?.close(); } catch { /* already closed */ }
  chrome.kill();
  await sleep(500);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* Windows may still hold a file; the temp dir is cleaned by the OS later */ }
}