/* 分发建议：稿子写好了，发到哪、怎么发，发布前还要查什么。按场景、市场和品类读一份发布建议（/api/distribution），
   外加一篇可以带回知乎的想法草稿。写稿那一步交过来的稿子，会把场景、市场、品类带进来。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const num = O.num;
  const $ = (selector, root = document) => root.querySelector(selector);
  // 平台限制的字段名说成人话
  const LIMITS = { title_max_chars: "标题", highlights_max_chars: "商品亮点", subject_max_chars: "主题", caption_max_chars: "文案", text_max_chars: "正文", body_max_chars: "正文", body_max_words: "正文词数" };
  const KINDS = { listing: "商品页", image_or_reels: "图片或短视频", post: "帖子", short_video: "短视频", video: "视频", article: "文章" };
  // 检查清单里几条写给开发者看的话，换成给运营看的
  const CHECKS = { evidence: ["每个说法都能指回买家原话或知乎原文", ""], publish: ["发布由你完成", "建议和草稿都准备好了，最后一步由你发出去。"] };
  const state = { scenario: "", market: "", category: "", busy: false, ticket: 0 };

  const limits = (platform) => Object.entries(platform).filter(([key]) => /max|bullets$|hashtags/.test(key)).map(([key, value]) => {
    if (key === "bullets") return `写 ${value} 点`;
    if (key === "hashtags") return `标签 ${value.min}–${value.max} 个`;
    if (key === "bullet_max_chars") return `每点不超过 ${value} 字符`;
    return `${LIMITS[key] || key}不超过 ${value} 字符`;
  }).join("，");

  function mount(host, ctx) {
    const demo = O.demo();
    const scenarios = (O.state.scenarios || []).filter((row) => row.id !== "demo");
    const current = () => scenarios.find((row) => row.id === $("#dist-scenario", host).value) || scenarios[0] || {};
    host.innerHTML = `<p class="lead">${esc(ctx.cap.summary)}</p>
      <div class="filters">
        <label>场景<select id="dist-scenario">${O.options(scenarios.map((row) => [row.id, row.official || row.name || row.id]), state.scenario || "ecommerce")}</select></label>
        <label>市场<select id="dist-market"></select></label>
        <label>${esc(O.scenario("ecommerce")?.subject_label || "品类")}<select id="dist-category"></select></label>
        <button type="button" class="primary" id="dist-run">${esc(ctx.cap.verb)}</button>
        <span role="status"></span>
      </div><div class="tool-body"></div>`;
    const body = $(".tool-body", host);
    const status = $('[role="status"]', host);
    const fill = (values = {}) => {
      const scenario = current();
      $("#dist-market", host).innerHTML = O.options((scenario.markets || []).map((row) => [row.id, O.marketName(row.id)]), values.market || state.market || scenario.markets?.[0]?.id);
      $("#dist-category", host).innerHTML = O.options((scenario.subjects || []).map((row) => [row.id, O.categoryName(row.id)]), values.category || state.category || scenario.subjects?.[0]?.id);
    };
    fill();
    $("#dist-scenario", host).addEventListener("change", () => { fill(); O.result.hide(); body.innerHTML = ""; });
    const go = async () => {
      if (state.busy) return;
      state.scenario = $("#dist-scenario", host).value;
      state.market = $("#dist-market", host).value;
      state.category = $("#dist-category", host).value;
      const mine = ++state.ticket;
      state.busy = true;
      O.result.hide();
      body.innerHTML = O.ui.loading("正在整理这个市场的发布建议…");
      try {
        const plan = await O.api(`/api/distribution?market=${encodeURIComponent(state.market)}&category=${encodeURIComponent(state.category)}&scenario=${encodeURIComponent(state.scenario)}`);
        if (mine !== state.ticket || !body.isConnected) return;
        body.innerHTML = "";
        render(plan, ctx);
      } catch (error) {
        if (mine !== state.ticket || !body.isConnected) return;
        O.report(error);
        body.innerHTML = O.ui.fail(error, '<button type="button" class="ghost" data-retry>再试一次</button>');
        body.querySelector("[data-retry]").addEventListener("click", go);
      } finally { state.busy = false; }
    };
    if (demo) for (const field of host.querySelectorAll("select")) { field.disabled = true; field.title = "线上演示只录了卖货 · 日本 · 美妆"; }
    $("#dist-run", host).addEventListener("click", go);
    for (const select of host.querySelectorAll("select")) select.addEventListener("change", () => { status.textContent = ""; });
    go();
  }

  function render(plan, ctx) {
    const platforms = plan.platforms || [];
    const tags = plan.hashtag_candidates || {};
    const questions = plan.zhihu_questions || {};
    const idea = plan.zhihu_idea || {};
    O.result.show({
      kicker: `${esc(plan.market_name)} · ${esc(plan.category_name)}${plan.receiver ? ` · 写给${esc(plan.receiver)}` : ""}`,
      title: platforms.length ? `发到：${platforms.map((platform) => esc(platform.name)).join("、")}` : "这个市场不作出海分发目标",
      verdict: platforms.length ? `<p>每个渠道有自己的形式要求，发布前把下面的检查过一遍。</p>` : '<p class="muted">这个场景和市场没有登记要发的渠道。</p>',
      sections: [
        { title: "每个渠道的形式要求", html: `<ul class="plain">${platforms.map((platform) => `<li><b>${esc(platform.name)}</b> <span class="small muted">${KINDS[platform.kind] ? ` · ${esc(KINDS[platform.kind])}` : ""}${limits(platform) ? ` · ${esc(limits(platform))}` : ""}</span>${platform.note ? `<p class="small">${esc(platform.note)}</p>` : ""}</li>`).join("") || "<li>无</li>"}</ul>` },
        { title: "发布前检查", html: `<ul class="plain">${(plan.checks || []).map((check) => { const plain = CHECKS[check.id]; return `<li><b>${esc(plain ? plain[0] : check.title)}</b>${plain ? (plain[1] ? `<span class="small muted">　${esc(plain[1])}</span>` : "") : `　<span class="small muted">${esc(check.detail)}</span>`}</li>`; }).join("")}</ul>` },
        (plan.local_notes || []).length ? { title: "当地要注意的写法", fold: true, html: `<ul class="plain">${plan.local_notes.map((note) => `<li>${esc(note)}</li>`).join("")}</ul>` } : null,
        (tags.tags || []).length ? { title: "标签候选", fold: true, html: `<div class="tags">${tags.tags.map((tag) => `<span class="tag">#${esc(tag)}</span>`).join("")}</div><p class="small muted">${esc(tags.caveat || "")} ${esc(tags.source || "")}</p>` } : null,
        { title: "带回知乎", note: "想法草稿只负责写好，发布由你来", fold: true, html: idea.text ? `<div class="paper idea">${esc(idea.text)}</div><div class="form-actions"><button type="button" class="ghost" id="dist-copy-idea">复制草稿</button></div><p class="small muted">${esc(idea.note || "")}</p>` : '<p class="muted">这次没有生成想法草稿。</p>'
          + ((questions.questions || []).length ? `<h4>知乎上可以去回答的问题</h4><ul class="plain questions">${questions.questions.map((row) => `<li>${O.link(row.url || row.Url || "", row.title || row.Title || row.Name || "问题")}</li>`).join("")}</ul>` : '<p class="small muted">还没接上知乎，暂时没有可回答的问题推荐。</p>'),
          mount: (node) => $("#dist-copy-idea", node)?.addEventListener("click", (event) => O.copy(idea.text, event.currentTarget)) },
      ],
      next: [{ label: "换一个市场或品类再看", onClick: () => { O.panel.unfold(); O.result.hide(); } }],
    });
    O.debug.add("平台限制的原始字段", `<dl class="kv">${platforms.map((platform) => `<dt>${esc(platform.id || platform.name)}</dt><dd>${esc(platform.kind || "")} · ${Object.entries(platform).filter(([key, value]) => typeof value !== "string" && value !== null).map(([key, value]) => `${esc(key)}：${esc(JSON.stringify(value))}`).join("；") || "—"}</dd>`).join("")}</dl>
      <p class="small">${esc(plan.language ? `稿子的语言代码：${plan.language}` : "")}</p>
      <ul class="plain small">${(plan.caveats || []).map((note) => `<li>${esc(note)}</li>`).join("")}</ul>
      ${questions.configured === false ? `<p class="small">问题推荐：${esc(questions.note || "")}</p>` : ""}`);
  }

  // 上一步（写稿）交过来的稿子：按它的场景、市场和品类看发布建议
  const accept = async (artifact) => {
    const p = artifact.payload || {};
    const select = document.getElementById("dist-scenario");
    if (!select || !O.scenario(p.scenario)) return;
    state.market = p.market || "";
    state.category = p.category || "";
    select.value = p.scenario;
    select.dispatchEvent(new Event("change"));  // 市场和品类的选项跟着场景换，并带上稿子的那一个
    document.getElementById("dist-run")?.click();
  };

  O.capability("distribute", { mount, accept });
})();
