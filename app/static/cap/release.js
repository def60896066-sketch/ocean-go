/* 渠道发布包：从一次运行的洞察里选一个买家最在意的点，填上确认过的商品事实，一次生成 Amazon 商品页和短视频两份稿。
   写稿结果页和卖点调研结果页都会放这一个面板（O.use("release").mount(host, ev, { pick })）。数据来自 /api/distribution/package。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const MARKETS = new Set(["JP", "DE", "FR", "ES", "US"]);  // 有评论库、也有商品页模板的站点
  const FACT_STATES = { ready: "已用于起草", needs_localization: "要补一句当地语言的说法", needs_review: "要你核对" };
  const CHANNELS = [
    { id: "amazon_listing", name: "Amazon 商品页", goal: "帮正在比较商品的买家快速确认选购信息", fields: "标题、商品要点、配图建议" },
    { id: "instagram_reels", name: "Instagram Reels", goal: "用短视频直观展示同一个卖点", fields: "开头、分镜、配文和素材清单" },
  ];
  const available = (ev) => ev.task.scenario === "ecommerce" && MARKETS.has(ev.task.market);

  // 可以当「切入点」的卖点：优先用按商品类型筛出来的洞察，其次调研发现，再其次内容策略里带依据的方面
  function options(ev, ledger) {
    const focus = ev.views?.audience_focus;
    if (focus?.insights?.length) return focus.insights.slice(0, 3);
    const research = ev.views?.research;
    if (research) {
      const rows = research.findings.slice(0, 5).filter((row) => ledger.has(row.release_id));
      const unique = new Map(rows.map((row) => [row.release_id, { ...row, id: row.release_id, evidence_id: row.release_id }]));
      if (unique.size) return [...unique.values()];
    }
    const strategy = ev.views?.content?.strategy;
    const seen = new Set();
    const related = [];
    for (const row of [...(strategy?.lead_with || []), ...(strategy?.add_points || [])]) {
      const id = row.evidence?.find((candidate) => ledger.has(candidate));
      if (!id || !row.aspect || seen.has(row.aspect)) continue;
      seen.add(row.aspect);
      const entry = ledger.get(id);
      related.push({ id, evidence_id: id, aspect: row.aspect, label: row.label_zh || row.label || row.aspect,
        quote: entry.quotes?.[0]?.text || entry.text || "", voice_id: entry.quotes?.[0]?.voice_id,
        action: `核实这款商品有没有能展示的${row.label_zh || row.label || row.aspect}信息` });
      if (related.length === 3) break;
    }
    return related;
  }

  function download(text, filename) { O.download(text, filename); }
  const listLines = (title, rows) => (rows?.length ? [`### ${title}`, "", ...rows.map((row) => `- ${row}`), ""] : []);
  const channelMarkdown = (channel) => [`## ${channel.name}`, "", channel.goal, "", channel.text, "", ...listLines("素材准备", channel.assets), ...listLines("人工复核", channel.checks)].join("\n");
  function packageMarkdown(result, chosen) {
    const source = chosen.voice_id || chosen.evidence_id;
    return [`# Ocean go 渠道发布包`, "", `${result.market} · 待人工审核`, "", `## 内容切入点 · ${result.insight.label}`, "",
      ...(chosen.quote ? [`> ${chosen.quote.replace(/\s+/g, " ")}`, ""] : []), ...(source ? [`评论出处 · ${source}`, ""] : []), ...(chosen.url ? [chosen.url, ""] : []),
      "## 可用于起草的商品事实", "", ...result.facts.filter((fact) => fact.status === "ready").map((fact) => `- ${fact.text}${fact.localized && fact.localized !== fact.text ? ` → ${fact.localized}` : ""}`), "",
      ...result.channels.map(channelMarkdown)].join("\n");
  }

  function mount(host, ev, { pick } = {}) {
    const ledger = new Map((ev.evidence || []).map((entry) => [entry.id, entry]));
    const insightOptions = options(ev, ledger);
    const focus = ev.views?.audience_focus;
    const focusUsed = !!focus?.insights?.length;
    const chosen = insightOptions.find((row) => row.id === pick) || insightOptions[0];
    const state = { chosen, output: null, request: null, dirty: false, error: "" };
    const cited = (row) => (ledger.has(row.evidence_id) ? `<button type="button" class="src" data-cite="${esc(row.evidence_id)}">看买家原话</button>` : row.voice_id ? `<span class="small muted">${esc(row.voice_id)}</span>` : "");
    const veterans = (ev.views?.veterans?.evidence || []).map((id) => ledger.get(id))
      .filter((entry) => entry && /内容|文案|商品页|详情页|本地化|素材|短视频|卖点/.test(`${entry.title} ${entry.text}`)).slice(0, 2);
    const flagged = [...new Set((ev.views?.content?.claim_flags || []).map((flag) => flag.match).filter(Boolean))];
    const scope = focusUsed ? `按这件商品的类型筛出 ${O.num(focus.matched)} 条相关评论，用来决定先讲什么。` : "目前只有整个品类的评论样本，适合提出假设；最好再用同类商品的反馈核实。";
    host.innerHTML = `<p class="lead">选一个买家最在意的点，填上确认过的商品事实，一次生成两份稿。</p>
      <div class="release-part">
        <h4>先选要讲什么${focusUsed ? ' <span class="tag">同类商品的评论</span>' : ""}</h4>
        <p class="small muted">${esc(scope)}</p>
        ${insightOptions.length ? `<div class="choices" role="radiogroup" aria-label="选一个内容切入点">${insightOptions.map((row, index) => `<label class="choice">
            <input type="radio" name="release-insight-choice" value="${esc(row.id)}" ${row.id === chosen?.id ? "checked" : ""}>
            <div><b>${esc(row.label)}</b>${Number.isFinite(row.mentions) ? `<span class="small muted"> · ${O.num(row.mentions)} 条评论提到</span>` : ""}
            ${row.quote ? `<q>${esc(row.quote)}</q>` : ""}
            ${row.action ? `<small>${esc(row.action)}</small>` : ""}</div>${cited(row)}</label>`).join("")}</div>`
          : '<p class="note warn">这次没有能用来写内容的买家评论。可以换一个有评论样本的品类，或者先去做卖点调研。</p>'}
        ${veterans.length ? `<details class="more"><summary>看看知乎上做内容的人怎么说</summary><div class="more-body"><ul class="plain">${veterans.map((entry) => `<li><button type="button" class="src" data-cite="${esc(entry.id)}">${esc(entry.title || "知乎原文")}</button></li>`).join("")}</ul></div></details>` : ""}
        ${focusUsed && focus.method ? `<details class="more"><summary>这些评论是怎么筛出来的</summary><div class="more-body"><p class="small muted">${Number.isFinite(focus.scanned) ? `从 ${O.num(focus.scanned)} 条去重后的评论里筛。` : ""}${esc(focus.method)}</p></div></details>` : ""}
      </div>
      <div class="release-part">
        <h4>填上确认过的商品事实</h4>
        ${flagged.length ? `<p class="note warn">原稿里要核对的说法：${flagged.map((value) => `「${esc(value)}」`).join("、")}。两份稿只从下面的事实起草。</p>` : ""}
        <form class="release-form">
          <label class="field"><span>已确认的商品事实<span class="help">一行一条</span></span><textarea class="facts-input" rows="3" maxlength="2000" placeholder="例如：质地：清爽水状；容量：30 mL。已经有当地语言的说法时，可以写成「原文｜当地语言」">${esc(ev.task.product_facts || "")}</textarea></label>
          <div class="form-actions"><button type="button" class="link facts-example">填入示例</button><button type="submit" class="btn ghost strong" ${state.chosen ? "" : "disabled"}>生成两份渠道稿</button></div>
        </form>
        <div class="release-status" role="status" aria-live="polite"></div>
        <div class="release-facts"></div>
      </div>
      <div class="release-part release-channels"></div>
      <div class="release-notes"></div>`;

    const $ = (selector) => host.querySelector(selector);
    const input = $(".facts-input");
    const submit = host.querySelector('[type="submit"]');
    const status = $(".release-status");
    const cards = $(".release-channels");
    const facts = $(".release-facts");
    const notes = $(".release-notes");
    let exportAll = null;

    function present() {
      const output = state.output;
      const ready = output?.status === "ready_for_review";
      const busy = !!state.request;
      const canExport = ready && !state.dirty && !busy;
      const anyContent = (output?.channels || []).some((channel) => channel.text);
      submit.disabled = !state.chosen || busy;
      submit.textContent = busy ? "正在生成两份渠道稿…" : state.dirty || output ? "更新两份渠道稿" : "生成两份渠道稿";
      const messages = {
        ready_for_review: "两份渠道稿可以看了。发布前请确认素材、措辞和平台要求。",
        needs_facts: "要把所选卖点相关的商品事实补上，才能起草。",
        needs_localization: "有几条事实要补一句当地语言的说法。",
        needs_review: "有几条事实要你先核对，改好后再更新。",
      };
      const text = busy ? "正在生成两份渠道稿…" : state.error || (state.dirty ? "切入点和商品事实改过了。更新一下，两份稿才是新的。" : messages[output?.status] || "");
      status.textContent = text;
      status.className = `release-status${state.error ? " bad" : ""}`;
      cards.innerHTML = output ? `<h4>两份渠道稿</h4>${output.channels.map((entry) => channelCard(entry, canExport, state.dirty || busy)).join("")}` : "";
      facts.innerHTML = (output?.facts || []).length && !state.dirty && !busy
        ? `<h4>用到的商品事实</h4><ul class="plain small">${output.facts.map((fact) => `<li>${esc(fact.text)}<span class="tag ${fact.status === "ready" ? "ok" : "warn"}">${esc(FACT_STATES[fact.status] || fact.status)}</span>
            ${fact.supports_insight && fact.status === "ready" ? '<span class="small muted">支撑所选的卖点</span>' : ""}
            ${fact.localized && fact.localized !== fact.text ? `<span class="small muted">当地语言的说法 · ${esc(fact.localized)}</span>` : ""}${fact.reason ? `<div class="small muted">${esc(fact.reason)}</div>` : ""}</li>`).join("")}</ul>` : "";
      notes.innerHTML = output?.notes?.length && !state.dirty && !busy ? `<h4>发布前要准备的</h4><ul class="plain">${output.notes.map((note) => `<li>${esc(note)}</li>`).join("")}</ul>` : "";
      if (canExport && anyContent) {
        if (!exportAll) {
          exportAll = document.createElement("button");
          exportAll.type = "button";
          exportAll.className = "btn ghost";
          exportAll.textContent = "导出整个发布包";
          exportAll.addEventListener("click", () => { download(packageMarkdown(state.output, state.chosen), `Ocean go_${ev.task.market}_${ev.run_id}_发布包.md`); });
        }
        cards.querySelector("h4").append(exportAll);
      } else if (exportAll?.isConnected) exportAll.remove();
    }
    function channelCard(channel, canExport, stale) {
      const meta = CHANNELS.find((item) => item.id === channel.id) || { name: channel.id, goal: "", fields: "" };
      const list = (title, rows) => (rows?.length ? `<div><h4>${title}</h4><ul class="plain small">${rows.map((row) => `<li>${esc(row)}</li>`).join("")}</ul></div>` : "");
      const sections = stale ? [] : (channel.sections || []).filter((section) => section.text);
      return `<article class="channel"><h4>${esc(meta.name)} <span class="small muted">${esc(meta.goal)}</span></h4>
        ${sections.length ? sections.map((section) => `<div class="d-field"><div class="d-label">${esc(section.label)}</div><div class="unit"><div class="foreign">${esc(section.text)}</div></div></div>`).join("") : `<p class="small muted">${stale ? "切入点或事实改过了，更新后才有新的稿。" : esc(meta.fields)}</p>`}
        ${!stale ? list("素材准备", channel.assets) + list("人工复核", channel.checks) : ""}
        ${canExport && channel.text ? `<div class="form-actions"><button type="button" class="ghost" data-release-copy="${esc(channel.id)}">复制这份稿</button><button type="button" class="ghost" data-release-download="${esc(channel.id)}">导出这份稿</button></div>` : ""}</article>`;
    }
    function invalidate() {
      state.request?.abort();
      state.request = null;
      state.error = "";
      state.dirty = !!state.output;
      present();
    }
    host.querySelectorAll('input[name="release-insight-choice"]').forEach((option) => {
      option.addEventListener("change", () => { state.chosen = insightOptions.find((row) => row.id === option.value); invalidate(); });
    });
    $(".facts-example").addEventListener("click", () => {
      input.value = ev.task.product_facts || "商品名称：烟酰胺面部精华\n容量：30 mL\n质地：水状";
      if (!ev.task.product_facts) O.toast("填的是日本精华的示例事实。换成你自己的商品时，请改成核实过的信息。");
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
    });
    input.addEventListener("input", () => { if (state.output || state.request || state.error) invalidate(); });
    host.querySelector(".release-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!state.chosen || state.request) return;
      const request = new AbortController();
      state.request = request;
      state.error = "";
      present();
      try {
        const data = await O.api("/api/distribution/package", { body: { run_id: ev.run_id, insight_id: state.chosen.id, facts: input.value.trim(), use_llm: O.ready("llm") }, signal: request.signal });
        if (state.request !== request || !host.isConnected) return;
        state.output = data;
        state.dirty = false;
      } catch (error) {
        if (state.request === request && host.isConnected && error?.name !== "AbortError") { state.error = O.say(error); state.dirty = !!state.output; }
      } finally {
        if (state.request === request) { state.request = null; if (host.isConnected) present(); }
      }
    });
    cards.addEventListener("click", async (event) => {
      const button = event.target.closest("[data-release-copy], [data-release-download]");
      if (!button || !state.output || state.dirty || state.request) return;
      const channel = state.output.channels.find((item) => item.id === (button.dataset.releaseCopy || button.dataset.releaseDownload));
      if (!channel?.text) return;
      if (button.dataset.releaseDownload) { download(channelMarkdown(channel), `Ocean go_${ev.task.market}_${channel.id}.md`); return; }
      await O.copy(channel.text, button);
    });
    present();
    return () => state.request?.abort();
  }

  O.part("release", { available, mount });
})();
