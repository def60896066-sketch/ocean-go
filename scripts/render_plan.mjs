// Render the plan document: Markdown -> print-ready HTML (same folder as the images) -> PDF through the
// installed Chrome's print engine. Vector text, A4, Song body / Hei headings, three-line tables, page numbers.
//
//   node scripts/render_plan.mjs [source.md] [output.pdf]  (from the project root)
//
// Playwright is not installed on this machine, so the page is driven over the DevTools protocol directly;
// the same @page / font / break rules the skill asks for are applied in the stylesheet below.
import { spawn } from "node:child_process";
import { readFileSync, writeFileSync, mkdtempSync, rmSync, statSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const mdPath = process.argv[2] || "docs/产品说明计划书_Ocean go_20261205_v2.md";
const pdfPath = process.argv[3] || mdPath.replace(/\.md$/, ".pdf");
const htmlPath = mdPath.replace(/\.md$/, ".html");

// ---------------------------------------------------------------- Markdown (the handful of forms this document uses) -> HTML
const esc = text => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
// A web address is kept whole on one line, and " · " stays on one line with the words on both sides. Only
// addresses are matched (an http prefix, or a domain followed by a path), so model names such as
// deepseek-v4.1-flash are left alone.
const URL = /\b(?:https?:\/\/[^\s）)]+|[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\/[\w./?=&%-]*)/gi;
const inline = text => esc(text).replace(URL, '<span class="url">$&</span>').replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>").replace(/ · /g, "\u00a0·\u00a0");
const lines = readFileSync(mdPath, "utf8").split(/\r?\n/).map(line => line.trimEnd());
const out = [];
let index = 0;
const titles = [];
while (lines[index] !== undefined && (lines[index] === "" || lines[index].startsWith("# "))) {
  if (lines[index].startsWith("# ")) titles.push(lines[index].slice(2).trim());
  index++;
}
const nextText = () => { while (lines[index] !== undefined && lines[index].trim() === "") index++; return lines[index]; };
const subtitle = nextText();
const title = titles.join(" ");
out.push(`<h1 class="title">${titles.map(esc).join("<br>")}</h1>`);
out.push(`<p class="subtitle">${inline(subtitle)}</p>`);
index++;
while (nextText() !== undefined && !nextText().startsWith("## ")) {
  const line = lines[index];
  if (line.startsWith("**在线产品")) out.push(`<p class="online">${inline(line)}</p>`);
  else if (line.startsWith("**摘要")) out.push(`<p class="abstract">${inline(line)}</p>`);
  else if (line.startsWith("**关键词")) out.push(`<p class="keywords">${inline(line)}</p>`);
  else out.push(`<p class="meta">${inline(line)}</p>`);
  index++;
}
const isTableRow = line => line !== undefined && /^\|/.test(line);
const splitRow = line => line.replace(/^\|/, "").replace(/\|\s*$/, "").split("|").map(cell => cell.trim());
// A caption and its table travel together: the pair is wrapped in one block that is never split across pages.
const table = start => {
  const rows = [];
  let cursor = start;
  while (isTableRow(lines[cursor])) { const row = splitRow(lines[cursor]); if (!row.every(cell => /^:?-{2,}:?$/.test(cell))) rows.push(row); cursor++; }
  const [head, ...body] = rows;
  out.push(`<table><thead><tr>${head.map(cell => `<th>${inline(cell)}</th>`).join("")}</tr></thead><tbody>${body.map(row => `<tr>${row.map(cell => `<td>${inline(cell)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
  return cursor;
};
let inAppendix = false;
let firstAppendixIntro = true;
while (index < lines.length) {
  const line = lines[index];
  if (line.trim() === "") { index++; continue; }
  if (line.startsWith("## ")) {
    const text = line.slice(3).trim();
    inAppendix = text.startsWith("附录");
    firstAppendixIntro = true;
    out.push(`<h2 class="${inAppendix ? "appendix" : ""}">${inline(text)}</h2>`);
    index++; continue;
  }
  if (line.startsWith("### ")) { out.push(`<h3>${inline(line.slice(4).trim())}</h3>`); index++; continue; }
  const figure = /^!\[(.+?)\]\((.+?)\)$/.exec(line);
  if (figure) { out.push(`<figure><img src="${esc(figure[2])}" alt="${esc(figure[1])}"><figcaption>${inline(figure[1])}</figcaption></figure>`); index++; continue; }
  if (isTableRow(line)) { out.push('<div class="tbl">'); index = table(index); out.push("</div>"); continue; }
  if (/^- /.test(line)) {
    const items = [];
    while (/^- /.test(lines[index] || "")) { items.push(lines[index].slice(2).trim()); index++; }
    out.push(`<ul>${items.map(item => `<li>${inline(item)}</li>`).join("")}</ul>`); continue;
  }
  if (/^\d+\. /.test(line)) {
    const items = [];
    while (/^\d+\. /.test(lines[index] || "")) { items.push(lines[index].replace(/^\d+\. /, "").trim()); index++; }
    out.push(`<ol>${items.map(item => `<li>${inline(item)}</li>`).join("")}</ol>`); continue;
  }
  const parts = [line.trim()];
  index++;
  while (lines[index] !== undefined && lines[index].trim() !== "" && !/^(##? |!\[|\||- |\d+\. )/.test(lines[index])) { parts.push(lines[index].trim()); index++; }
  const text = parts.join("");
  // A caption line may be followed by blank lines before its table (the usual Markdown spacing).
  let tableAt = index;
  while (lines[tableAt] !== undefined && lines[tableAt].trim() === "") tableAt++;
  if (/^表 \d+ /.test(text) && isTableRow(lines[tableAt])) {
    // Caption first, then the table, inside one wrapper so a page break cannot come between them.
    out.push(`<div class="tbl"><p class="tcap">${inline(text)}</p>`);
    index = table(tableAt);
    out.push("</div>");
  }
  else if (inAppendix && firstAppendixIntro) { out.push(`<p class="appendix-intro">${inline(text)}</p>`); firstAppendixIntro = false; }
  else out.push(`<p>${inline(text)}</p>`);
}
const head = esc(titles[0]);
// Notes on the page box live in the stylesheet below as /* */ comments. CSS has no "//" comments: a stray one is
// parsed as the start of a rule and swallows the next rule (that is how the figure rules were once lost).
const css = `
/* Page margins live here, not only in the print call: a CSS @page margin takes precedence in Chrome, and with
   "margin: 0" the body runs to the paper edge, under the footer page number. */
@page { size: A4; margin: 2.3cm 2.2cm 2.1cm 2.2cm; }
html, body { margin: 0; padding: 0; background: #fff; }
body { font-family: "SimSun", "宋体", "Songti SC", "Noto Serif CJK SC", serif; font-size: 10.5pt; line-height: 1.78; color: #000;
  text-align: justify; line-break: strict; overflow-wrap: anywhere; -webkit-print-color-adjust: exact; }
article { width: 100%; max-width: 17.2cm; margin: 0 auto; }
@media screen { body { padding: 1cm 0.5cm; } }
h1.title { font-family: "SimHei", "黑体", "Heiti SC", "Noto Sans CJK SC", sans-serif; font-size: 22pt; line-height: 1.45; font-weight: 700;
  text-align: center; margin: 1.1cm 0 0; }
p { margin: 0 0 3pt; text-indent: 2em; }
p.subtitle { text-align: center; font-size: 12pt; text-indent: 0; margin: 0.45cm 0 0.55cm; }
p.online, p.meta { text-align: center; text-indent: 0; margin: 0 0 2pt; }
p.online { font-family: "SimHei", "黑体", sans-serif; font-weight: 700; font-size: 11pt; }
p.meta { font-size: 9.5pt; margin-bottom: 0.4cm; }
p.abstract { margin-bottom: 4pt; }
h2 { font-family: "SimHei", "黑体", sans-serif; font-size: 14pt; font-weight: 700; margin: 16pt 0 7pt; break-after: avoid; page-break-after: avoid; break-inside: avoid; }
h3 { font-family: "SimHei", "黑体", sans-serif; font-size: 12pt; font-weight: 700; margin: 11pt 0 5pt; break-after: avoid; page-break-after: avoid; break-inside: avoid; }
h2.appendix { break-before: page; page-break-before: always; margin-top: 0; }
p.tcap { text-align: center; font-family: "SimHei", "黑体", sans-serif; font-weight: 700; text-indent: 0; margin: 10pt 0 3pt; }
.tbl { break-inside: avoid; page-break-inside: avoid; margin-bottom: 9pt; }
table { width: 100%; border-collapse: collapse; margin: 0; font-size: 9.5pt; line-height: 1.5; text-align: left; }
thead th { border-top: 1.6pt solid #000; border-bottom: 0.9pt solid #000; padding: 4pt 5pt; font-weight: 700; text-align: left; }
tbody td { padding: 3.5pt 5pt; vertical-align: top; }
tbody tr:last-child td { border-bottom: 1.6pt solid #000; }
/* Two screenshots per page: the height cap keeps the tallest pair (about 0.40 + 0.94 of the width) on one page.
   The margin is spelled out because the browser's default for figure is "1em 40px". */
figure { margin: 6pt 0 10pt; text-align: center; break-inside: avoid; page-break-inside: avoid; }
figure img { max-width: 100%; max-height: 15.2cm; }
figcaption { font-family: "SimHei", "黑体", sans-serif; font-weight: 700; font-size: 10.5pt; line-height: 1.5; margin-top: 4pt; }
ol, ul { margin: 0 0 6pt; padding-left: 2.4em; }
li { margin: 0 0 2pt; }
code { font-family: "Consolas", "Courier New", monospace; font-size: 9.5pt; }
.url { white-space: nowrap; }
/* A paragraph with a web address is aligned left: an address that does not fit the line moves whole to the next
   line, and the line before it simply ends early — which reads far better than spreading its characters out to
   justify it, or cutting an address in half. */
p:has(.url):not(.online) { text-align: left; }
`;
const html = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Ocean go 出海用户调研智能体的产品说明计划书：能做什么，怎么用，用起来怎么样。">
<title>${head} ${esc(titles[1] || "")}</title>
<style>${css}</style>
</head>
<body>
<article>
${out.join("\n")}
</article>
</body>
</html>
`;
writeFileSync(htmlPath, html, "utf8");

// ---------------------------------------------------------------- HTML -> PDF with the installed Chrome
const chromePath = [process.env.CHROME_PATH, "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"].find(p => p && exists(p));
if (!chromePath) { console.error("Chrome not found"); process.exit(2); }
function exists(p) { try { return !!statSync(p); } catch { return false; } }
const sleep = ms => new Promise(r => setTimeout(r, ms));
const port = 9800 + Math.floor(Math.random() * 150);
const profile = mkdtempSync(join(tmpdir(), "zcode-chrome-print-"));
const chrome = spawn(chromePath, ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--allow-file-access-from-files",
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, "--window-size=1240,1754", "about:blank"], { stdio: "ignore" });
try {
  let page;
  for (let attempt = 0; attempt < 80 && !page; attempt++) { await sleep(250); try { page = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json(); } catch { /* starting */ } }
  if (!page) throw new Error("Chrome did not open the debugging port in time");
  const socket = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { socket.onopen = res; socket.onerror = () => rej(new Error("DevTools connection failed")); });
  let nextId = 0; const pending = new Map();
  socket.onmessage = event => { const m = JSON.parse(event.data); if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result); } };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++nextId; pending.set(id, { resolve: res, reject: rej }); socket.send(JSON.stringify({ id, method, params })); });
  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1240, height: 1754, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: pathToFileURL(join(process.cwd(), htmlPath)).href });
  for (let attempt = 0; attempt < 200; attempt++) {
    const state = await send("Runtime.evaluate", { expression: "document.readyState === 'complete' && [...document.images].every(i => i.complete && i.naturalWidth > 0)", returnByValue: true });
    if (state.result.value) break;
    await sleep(150);
  }
  await send("Runtime.evaluate", { expression: "document.fonts.ready.then(() => Promise.all([...document.images].map(i => i.decode().catch(() => {}))))", awaitPromise: true });
  const missing = await send("Runtime.evaluate", { expression: "[...document.images].filter(i => !(i.naturalWidth > 0)).map(i => i.getAttribute('src'))", returnByValue: true });
  if (missing.result.value.length) throw new Error("images not loaded: " + missing.result.value.join(", "));
  await sleep(400);
  const cm = 1 / 2.54;
  const pdf = await send("Page.printToPDF", {
    landscape: false, displayHeaderFooter: true, printBackground: true, preferCSSPageSize: false,
    paperWidth: 21 * cm, paperHeight: 29.7 * cm, marginTop: 2.3 * cm, marginBottom: 2.1 * cm, marginLeft: 2.2 * cm, marginRight: 2.2 * cm,
    headerTemplate: "<div></div>",
    footerTemplate: '<div style="width:100%;text-align:center;font-size:10px;font-family:\'Times New Roman\',\'SimSun\',serif;color:#000;"><span class="pageNumber"></span></div>',
  });
  writeFileSync(pdfPath, Buffer.from(pdf.data, "base64"), "utf8");
  console.log(`wrote ${htmlPath} and ${pdfPath} (${Math.round(Buffer.from(pdf.data, "base64").length / 1024)} KB, ${out.length} blocks)`);
} finally {
  try { socket?.close(); } catch { /* closed */ }
  chrome.kill(); await sleep(500);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* OS cleans later */ }
}
