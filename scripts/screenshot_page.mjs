// Screenshot a page of the workbench after it has finished rendering, for plan documents and rehearsal notes.
// Headless Chrome's own --screenshot flag fires before a streamed agent report arrives; this waits for a selector.
//
//   node scripts/screenshot_page.mjs <url> <out.png> [--wait "#agent-report .report-section"] [--width 1440] [--height 2400] [--settle 800] [--timeout 60]
//
// Example (open 迎客 and run its first example):
//   node scripts/screenshot_page.mjs "http://127.0.0.1:8180/?scenario=gba_life&run=1" build/screens/gba.png
//
// Starts Chrome with its own temporary profile on a random debugging port, drives it over the DevTools protocol
// (Node 22 or newer: uses the built-in WebSocket), waits until the selector has at least one match, captures the
// full page, then closes that Chrome process and deletes the profile. It never touches a browser you have open.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [url, out, ...rest] = process.argv.slice(2);
const option = (name, fallback) => (rest.includes(name) ? rest[rest.indexOf(name) + 1] : fallback);
if (!url || !out) {
  console.error("usage: node scripts/screenshot_page.mjs <url> <out.png> [--wait selector] [--width n] [--height n] [--settle ms] [--timeout s]");
  process.exit(2);
}
const waitSelector = option("--wait", "#agent-report .report-section");
const width = Number(option("--width", 1440));
const height = Number(option("--height", 2400));
const settle = Number(option("--settle", 800));
const timeoutSeconds = Number(option("--timeout", 60));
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

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const port = 9400 + Math.floor(Math.random() * 400);
const profile = mkdtempSync(join(tmpdir(), "zcode-chrome-page-"));
const chrome = spawn(chromePath, ["--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, `--window-size=${width},${Math.min(height, 2160)}`, "about:blank"], { stdio: "ignore" });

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
    }
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++nextId;
    pending.set(id, { resolve, reject });
    socket.send(JSON.stringify({ id, method, params }));
  });
  const count = async () => {
    const result = await send("Runtime.evaluate", { expression: `document.querySelectorAll(${JSON.stringify(waitSelector)}).length`, returnByValue: true });
    return Number(result.result.value);
  };

  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url });  // through the protocol, so an & in the page's own query string survives
  const deadline = Date.now() + timeoutSeconds * 1000;
  while ((await count()) === 0) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${waitSelector}`);
    await sleep(250);
  }
  await sleep(settle);
  const shot = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
  writeFileSync(out, Buffer.from(shot.data, "base64"));
  console.log(`saved ${out} (${waitSelector} matched, ${width}x${height})`);
} finally {
  try { socket?.close(); } catch { /* already closed */ }
  chrome.kill();
  await sleep(500);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* Windows may still hold a file; the temp dir is cleaned by the OS later */ }
}
