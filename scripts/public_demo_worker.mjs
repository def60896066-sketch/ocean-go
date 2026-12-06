const fallback = "https://zhichuhai-showcase.zhichuhai-s3.workers.dev/workbench";
export default {
  async fetch(request, env) {
    const incoming = new URL(request.url);
    const navigation = request.method === "GET" && incoming.pathname === "/";
    try {
      const upstream = new URL("http://127.0.0.1:8196");
      upstream.pathname = incoming.pathname;
      upstream.search = incoming.search;
      const forwarded = new Request(upstream, request);
      const response = await env.WORKBENCH.fetch(forwarded, { redirect: "manual" });
      if (![502, 503, 504].includes(response.status) || !navigation) return response;
    } catch {
      if (!navigation) {
        return Response.json({ detail: "实时工作台暂不可用，请稍后重试。", replay: fallback },
          { status: 503, headers: { "Cache-Control": "no-store" } });
      }
    }
    return new Response(`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Ocean go</title>
      <main><h1>实时工作台暂不可用</h1><p>可以继续查看录制的上新与调研案例。</p><a href="${fallback}">打开案例回放</a></main>`,
      { status: 503, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } });
  }
};
