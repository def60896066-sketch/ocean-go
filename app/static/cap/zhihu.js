/* 知乎经验：做过这个市场的人，在知乎上是怎么说的。输入几个关键词，搜知乎站内的内容，每条都能点回原文。
   知乎接口没接上、请求太快或者今天的次数用完了，页面上都说人话；接口返回的错误码进「高级」。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const num = O.num;
  const $ = (selector, root = document) => root.querySelector(selector);
  const EXAMPLE = "美妆 出海 日本";
  const QUOTA_NAMES = { global_search: "全网搜索", zhihu_search: "知乎搜索", hot_list: "热榜", question_discovery: "问题发现", zhida_openai: "知乎直答", tools: "小工具", knowledge: "知识库", user_data: "知乎用户数据", creator: "创作能力" };
  const state = { query: "" };

  function mount(host, ctx) {
    if (O.demo()) { host.innerHTML = O.ui.empty("线上演示不开放实时查知乎", "跑出来的结果里带的知乎原文，可以逐条点开。"); return; }
    host.innerHTML = `<p class="lead">${esc(ctx.cap.summary)}</p>
      <div class="filters"><label>想查什么<input type="search" id="zhihu-q" maxlength="60" placeholder="例如：美妆 出海 日本" value="${esc(state.query)}"></label>
        <button type="button" class="primary" id="zhihu-search">${esc(ctx.cap.verb)}</button><button type="button" class="link" id="zhihu-example">填入示例</button>
        <button type="button" class="ghost" id="zhihu-quota">看今天还能查几次</button></div>
      <div class="tool-body" id="zhihu-body">${state.query ? "" : O.ui.empty("想了解哪个市场、哪个品类？", "写几个关键词，比如「美妆 出海 日本」。搜到的是知乎上的文章和回答，都能点回原文。")}</div>`;
    const body = $("#zhihu-body", host);
    const input = $("#zhihu-q", host);
    const search = async () => {
      const query = input.value.trim();
      if (!query) { body.innerHTML = O.ui.empty("先写几个关键词", "比如「美妆 出海 日本」：品类、要去的市场、想问的事。"); input.focus(); return; }
      state.query = query;
      body.innerHTML = O.ui.loading("正在搜知乎…");
      try {
        const result = await O.api(`/api/zhihu/search?q=${encodeURIComponent(query)}`);
        if (body.isConnected) show(result, body);
      } catch (error) {
        if (!body.isConnected) return;
        O.report(error);
        body.innerHTML = O.ui.fail(error, '<button type="button" class="ghost" data-retry>再试一次</button>');
        body.querySelector("[data-retry]").addEventListener("click", search);
      }
    };
    $("#zhihu-search", host).addEventListener("click", search);
    input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); search(); } });
    $("#zhihu-example", host).addEventListener("click", () => { input.value = EXAMPLE; search(); });
    $("#zhihu-quota", host).addEventListener("click", async () => {
      O.drawer.open("今天还能查几次", O.ui.loading("正在问知乎…"));
      try {
        const result = await O.api("/api/zhihu/quota");
        const rows = Array.isArray(result.data) ? result.data : (result.data?.Data || []);
        $("#drawer-body").innerHTML = result.error ? O.ui.fail(O.failure(quotaWords(result), { status: 200 })) : (rows.length
          ? `<ul class="plain">${rows.map((row) => `<li><b>${esc(QUOTA_NAMES[row.APIID] || row.APIName || row.APIID)}</b> 还剩 ${num(row.RemainingQuota)} 次<small class="muted"> · 今天共 ${num(row.TotalQuota)} 次，已用 ${num(row.TotalUsed)}</small></li>`).join("")}</ul>
            <p class="small muted">查询额度本身不扣次数。次数每天重置。</p>`
          : O.ui.empty("知乎没有说出还剩多少。", "稍后再试。"));
      } catch (error) { $("#drawer-body").innerHTML = O.ui.fail(error); }
    });
    if (state.query) search();
  }
  // 知乎那边的错误码，说成一句话
  const quotaWords = (result) => (/30001/.test(JSON.stringify(result.error)) ? "知乎那边说请求太频繁，或者今天的次数用完了。过一会儿再试。" : String(result.error?.message || result.error?.Message || "知乎那边没有回应，稍后再试。"));

  function show(result, body) {
    if (!result.configured) {
      body.innerHTML = O.ui.empty("还没有接上知乎", "接上以后重开服务，就能搜知乎上的经验。");
      O.debug.add("怎么接上", `<p class="small">${esc(result.next_step || "")}</p>`);
      return;
    }
    if (result.error) {
      O.debug.add("知乎返回的错误", `<pre>${esc(JSON.stringify(result.error, null, 2))}</pre>`);
      body.innerHTML = O.ui.fail(O.failure(quotaWords(result), { status: 200 }), '<button type="button" class="ghost" data-retry>再试一次</button>');
      body.querySelector("[data-retry]").addEventListener("click", () => $("#zhihu-search")?.click());
      return;
    }
    const items = (result.data && result.data.Items) || [];
    const empty = result.data?.EmptyReason;
    body.innerHTML = items.length
      ? `<ol class="plain zhihu-list">${items.map((item) => `<li><b>${O.link(item.Url, item.Title || "（没有标题）")}</b>
          <p class="small">${esc(String(item.ContentText || "").replace(/<\/?em>/g, ""))}</p>
          <span class="small muted">${esc(item.AuthorName || "")}${item.VoteUpCount != null ? ` · ${num(item.VoteUpCount)} 人赞同` : ""}${item.CommentCount != null ? ` · ${num(item.CommentCount)} 条评论` : ""}</span></li>`).join("")}</ol>
        ${result.cached ? '<p class="small muted">这是之前搜过的一份，没有再问知乎。</p>' : ""}`
      : O.ui.empty("知乎上没有搜到相关的内容", empty ? String(empty) : "换个说法试试：用品类的中文叫法，或者加上站点名。");
    O.debug.add("这次请求的原始返回", `<dl class="kv"><dt>条数</dt><dd>${num(items.length)}</dd><dt>缓存</dt><dd>${result.cached ? "是" : "否"}</dd></dl>
      <ul class="plain small">${items.map((item) => `<li>${esc(item.Title || "")} · 权威等级 ${esc(item.AuthorityLevel ?? "–")}</li>`).join("")}</ul>`);
  }

  O.capability("zhihu", { mount });
})();
