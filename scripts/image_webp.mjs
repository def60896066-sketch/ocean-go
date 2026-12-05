// Convert a picture to WebP with headless Chrome's canvas, for machines without Pillow or cwebp.
//
//   node scripts/image_webp.mjs <in.png> <out.webp> [--quality 0.92]
//
// Opens the picture in Chrome (it shows any picture as an image document), draws it on a canvas at its natural size
// and writes the encoded result. Prints the sizes before and after.
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [input, output, ...rest] = process.argv.slice(2);
const quality = Number(rest.includes("--quality") ? rest[rest.indexOf("--quality") + 1] : 0.92);
if (!input || !output) {
  console.error("usage: node scripts/image_webp.mjs <in.png> <out.webp> [--quality 0.92]");
  process.exit(2);
}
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
const profile = mkdtempSync(join(tmpdir(), "zcode-chrome-webp-"));
const chrome = spawn(chromePath, ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, "--window-size=1700,1000", "about:blank"], { stdio: "ignore" });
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
  await send("Page.navigate", { url: pathToFileURL(input).href });
  let data = null;
  for (let attempt = 0; attempt < 80 && !data; attempt++) {
    await sleep(250);
    const result = await send("Runtime.evaluate", { awaitPromise: true, returnByValue: true, expression: `(async () => {
      const img = document.querySelector("img");
      if (!img || !img.complete || !img.naturalWidth) return null;
      await img.decode();
      const canvas = document.createElement("canvas");
      canvas.width = img.naturalWidth; canvas.height = img.naturalHeight;
      canvas.getContext("2d").drawImage(img, 0, 0);
      return canvas.toDataURL("image/webp", ${quality});
    })()` });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    data = result.result.value;
  }
  if (!data) throw new Error("the picture did not load in Chrome");
  const bytes = Buffer.from(data.slice(data.indexOf(",") + 1), "base64");
  writeFileSync(output, bytes);
  console.log(`${readFileSync(input).length} -> ${bytes.length} bytes, quality ${quality}`);
} finally {
  try { socket?.close(); } catch { /* already closed */ }
  chrome.kill();
  await sleep(500);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* Windows may still hold a file; the temp dir is cleaned by the OS later */ }
}
