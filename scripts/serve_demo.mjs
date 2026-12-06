// Serves the packed public demo (showcase/workbench/worker.js) on 127.0.0.1 the way it is served online, so a change
// to the workbench can be checked against the recorded replay before anything is deployed.
//
//   node scripts/serve_demo.mjs [port]                 open http://127.0.0.1:8192/
//   node showcase/workbench/build-worker.cjs           repack after a change: the server picks up the new pack by itself
//
// Nothing here reaches the workbench backend or spends quota: every /api call is answered by the recorded replay or
// refused, and the Zhihu login answers "not available". It never touches port 8180.
import { watch } from "node:fs";
import http from "node:http";

const port = Number(process.argv[2] || 8192);
const origin = `http://127.0.0.1:${port}`;
const pack = new URL("../showcase/workbench/worker.js", import.meta.url);
const load = async () => (await import(`${pack.href}?${Date.now()}`)).default;
let worker = await load();
let loading = null;
// build-worker.cjs rewrites the file in place: wait a moment for the write to finish, then use the new pack
const reload = () => {
  loading ||= load().then((next) => { worker = next; console.log("picked up the repacked worker.js"); })
    .catch((error) => { console.error("worker.js could not be loaded:", String(error?.message || error)); })
    .finally(() => { loading = null; });
};
watch(pack, { persistent: false }, () => setTimeout(reload, 400));

http.createServer(async (request, response) => {
  try {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const init = { method: request.method, headers: request.headers };
    if (!["GET", "HEAD"].includes(request.method)) init.body = Buffer.concat(chunks);
    const answered = await worker.fetch(new Request(origin + request.url, init), {});
    response.writeHead(answered.status, Object.fromEntries(answered.headers));
    response.end(Buffer.from(await answered.arrayBuffer()));
  } catch (error) {
    response.writeHead(500, { "Content-Type": "text/plain; charset=utf-8" });
    response.end(String(error?.stack || error));
  }
}).listen(port, "127.0.0.1", () => console.log(`demo preview ${origin}/ (packed worker)`));
