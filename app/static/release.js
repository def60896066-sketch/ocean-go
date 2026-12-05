/* Reviewable channel packages share one selected insight and one set of confirmed product facts. */
(() => {
  const wb = window.workbench;
  if (!wb) return;
  const { esc } = wb;
  const markets = new Set(["JP", "DE", "FR", "ES", "US"]);
  const factStates = { ready: "已用于起草", needs_localization: "待本地化", needs_review: "待审核" };
  const channels = [
    { id: "amazon_listing", name: "Amazon 商品页", goal: "帮正在比较商品的用户快速确认选购信息", fields: "标题、商品要点、配图建议" },
    { id: "instagram_reels", name: "Instagram Reels", goal: "用短视频直观展示同一个卖点", fields: "开头、分镜、配文和素材清单" },
  ];
  const marketNumber = (value) => new Intl.NumberFormat("zh-CN").format(value);
  const available = (ev) => ev.task.scenario === "ecommerce" && markets.has(ev.task.market);

  function options(ev, ledger) {
    const focus = ev.views?.audience_focus;
    if (focus?.insights?.length) return focus.insights.slice(0, 3);
    const research = ev.views?.research;
    if (research) {
      const rows = research.findings.slice(0, 5).filter(row => ledger.has(row.release_id));
      const unique = new Map(rows.map(row => [row.release_id, { ...row, id: row.release_id, evidence_id: row.release_id }]));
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
      related.push({
        id, evidence_id: id, aspect: row.aspect, label: row.label_zh || row.label || row.aspect,
        quote: entry.quotes?.[0]?.text || entry.text || "",
        voice_id: entry.quotes?.[0]?.voice_id,
        action: `核实这款商品是否有可展示的${row.label_zh || row.label || row.aspect}信息`,
      });
      if (related.length === 3) break;
    }
    return related;
  }

  function download(content, filename) {
    const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function channelMarkdown(channel) {
    const items = (title, rows) => rows?.length ? [`### ${title}`, "", ...rows.map((row) => `- ${row}`), ""] : [];
    return [
      `## ${channel.name}`, "", channel.goal, "", channel.text, "",
      ...items("素材准备", channel.assets), ...items("人工复核", channel.checks),
    ].filter((line) => line !== undefined).join("\n");
  }

  function packageMarkdown(result, chosen) {
    const source = chosen.voice_id || chosen.evidence_id;
    const lines = [
      "# Ocean go 渠道发布包", "", `${result.market} · ${result.language} · 待人工审核`, "",
      `## 内容切入点 · ${result.insight.label}`, "",
      ...(chosen.quote ? [`> ${chosen.quote.replace(/\s+/g, " ")}`, ""] : []),
      ...(source ? [`评论出处 · ${source}`, ""] : []),
      ...(chosen.url ? [chosen.url, ""] : []),
      "## 可用于起草的商品事实", "",
      ...result.facts.filter((fact) => fact.status === "ready").map((fact) =>
        `- ${fact.id} · ${fact.text}${fact.localized && fact.localized !== fact.text ? ` → ${fact.localized}` : ""}`), "",
      ...result.channels.map(channelMarkdown),
    ];
    return lines.join("\n");
  }

  function mount(host, ev) {
    const ledger = new Map((ev.evidence || []).map((entry) => [entry.id, entry]));
    const insightOptions = options(ev, ledger);
    const focus = ev.views?.audience_focus;
    const focusUsed = !!focus?.insights?.length;
    const state = { chosen: insightOptions[0], output: null, request: null, dirty: false, error: "" };
    const scope = focusUsed
      ? `${focus.label} · ${focus.source_label} · 本次筛得 ${marketNumber(focus.matched)} 条相关文本`
      : `${ev.task.market_name} · ${ev.task.category_name} · 品类评论样本`;
    const focusText = focusUsed
      ? "按本次商品类型筛出的评论，用来决定先讲什么。"
      : "目前只有品类样本，适合提出内容假设。优先用同类商品的反馈核实。";
    const cite = (row) => ledger.has(row.evidence_id)
      ? `<button type="button" data-cite="${esc(row.evidence_id)}" class="release-evidence">查看原话出处</button>`
      : row.voice_id ? `<span class="release-source-id">${esc(row.voice_id)}</span>` : "";
    const veterans = (ev.views?.veterans?.evidence || [])
      .map((id) => ledger.get(id))
      .filter((entry) => entry && /内容|文案|商品页|详情页|本地化|素材|短视频|卖点/.test(`${entry.title} ${entry.text}`))
      .slice(0, 2);
    const veteransHtml = veterans.length ? `<details class="release-veterans">
      <summary>查看知乎同行经验</summary>
      <p>用来参考内容表达和素材准备。商品属性仍由运营核实。</p>
      <ul>${veterans.map((entry) => `<li><button type="button" class="release-evidence" data-cite="${esc(entry.id)}">${esc(entry.title || "知乎原文")}</button></li>`).join("")}</ul>
    </details>` : "";
    const flagged = [...new Set((ev.views?.content?.claim_flags || []).map((flag) => flag.match).filter(Boolean))];
    host.innerHTML = `<section class="card release-step" id="release-insight" aria-labelledby="release-insight-title">
      <header class="release-step-head">
        <div><h2 id="release-insight-title">用户洞察</h2><p>${esc(scope)}</p></div>
        ${focusUsed ? '<span class="release-scope-pill">同类商品样本</span>' : ""}
      </header>
      <p class="release-help" id="release-finding-help">${focusText} 选一个重点带入后续内容。 <button type="button" class="pill-btn" data-insight-dashboard>打开完整洞察看板</button></p>
      ${insightOptions.length ? `<div class="release-findings" role="radiogroup" aria-label="选择内容切入点" aria-describedby="release-finding-help">
        ${insightOptions.map((row, index) => `<article class="release-finding">
          <label><input type="radio" name="release-insight-choice" value="${esc(row.id)}" ${index === 0 ? "checked" : ""}><b>${esc(row.label)}</b></label>
          ${Number.isFinite(row.mentions) ? `<span class="release-mentions">${marketNumber(row.mentions)} 条提到</span>` : ""}
          ${row.quote ? `<blockquote${ev.task.market === "JP" ? ' lang="ja"' : ""}>${esc(row.quote)}</blockquote>` : ""}
          ${row.action ? `<p>${esc(row.action)}</p>` : ""}
          ${cite(row)}
        </article>`).join("")}
      </div>
      ${focusUsed && focus.method ? `<details class="release-method"><summary>样本筛选口径</summary><p>${Number.isFinite(focus.scanned) ? `从 ${marketNumber(focus.scanned)} 条去重评论中筛选。` : ""}${esc(focus.method)}</p></details>` : ""}`
      : '<p class="release-empty">本次没有可用于内容的评论证据。可以查看详细分析，或换用有评论样本的目标品类。</p>'}
      ${veteransHtml}
    </section>
    <section class="card release-step" id="release-content" aria-labelledby="release-content-title">
      <header class="release-step-head"><div><h2 id="release-content-title">内容生产</h2><p id="release-picked"></p></div></header>
      ${flagged.length ? `<p class="release-fact-question">原稿需要核对的说法：${flagged.map((value) => `「${esc(value)}」`).join("、")}。发布包从下方的商品事实起草。</p>` : ""}
      <form class="release-facts-form" id="release-facts-form">
        <label for="release-facts">已确认的商品事实</label>
        <textarea id="release-facts" rows="3" maxlength="2000" placeholder="一行一条，例如：质地：清爽水状" aria-describedby="release-facts-help release-fact-question">${esc(ev.task.product_facts || "")}</textarea>
        <div id="release-facts-help" class="release-help">只填团队已核实的商品信息。已有目标语言表述时，可写成「原文｜目标语言」。</div>
        <p id="release-fact-question" class="release-fact-question"></p>
        <button type="submit" class="primary" id="release-generate" ${state.chosen ? "" : "disabled"}>生成两份渠道稿</button>
      </form>
      <div id="release-fact-results"></div>
    </section>
    <section class="card release-step" id="release-distribution" aria-labelledby="release-distribution-title">
      <header class="release-step-head">
        <div><h2 id="release-distribution-title">分发辅助</h2><p>按渠道预览内容、准备素材，审核后由运营发布。</p></div>
        <button type="button" class="pill-btn" id="release-export" hidden>导出发布包</button>
      </header>
      ${ev.views?.research ? '<button type="button" class="pill-btn" data-insight-dashboard>回到调研记录验证结果</button>' : ''}
      <p id="release-status" class="release-status" role="status" aria-live="polite"></p>
      <div id="release-channels" class="release-channels"></div>
      <div id="release-notes"></div>
    </section>`;

    const $ = (selector) => host.querySelector(selector);
    const input = $("#release-facts");
    const submit = $("#release-generate");
    const exportAll = $("#release-export");
    const status = $("#release-status");
    const cards = $("#release-channels");
    const facts = $("#release-fact-results");
    const notes = $("#release-notes");
    const signalStage = (status) => document.dispatchEvent(new CustomEvent("workbench:release-state", { detail: { status } }));

    function updateChoice() {
      $("#release-picked").textContent = state.chosen ? `本次内容重点 · ${state.chosen.label}` : "等待读取用户洞察";
      const question = $("#release-fact-question");
      question.hidden = !state.chosen?.question;
      question.textContent = state.chosen?.question || "";
    }

    function present() {
      const output = state.output;
      const ready = output?.status === "ready_for_review";
      const busy = !!state.request;
      const canExport = ready && !state.dirty && !busy;
      const anyContent = (output?.channels || []).some((channel) => channel.text);
      exportAll.hidden = !canExport || !anyContent;
      submit.disabled = !state.chosen || busy;
      submit.textContent = busy ? "正在生成渠道稿…" : state.dirty || output ? "更新两份渠道稿" : "生成两份渠道稿";
      status.className = `release-status${ready && !busy && !state.error && !state.dirty ? " is-ready" : state.error ? " is-error" : ""}`;
      const messages = {
        ready_for_review: "两份渠道稿可供审核。发布前请确认素材、措辞和平台要求。",
        needs_facts: "补充所选卖点的商品事实后，再更新渠道稿。",
        needs_localization: "部分已确认事实需要补上目标语言表述。",
        needs_review: "部分商品事实需要人工核实，请调整后更新。",
      };
      status.textContent = busy ? "正在生成两份渠道稿…" : state.error || (state.dirty
        ? "内容重点或商品事实已修改。更新后即可使用新版渠道稿。"
        : messages[output?.status] || "生成后可查看两份渠道稿。");
      status.hidden = !state.chosen && !output;
      cards.innerHTML = channels.map((entry) => channelCard(output?.channels.find((item) => item.id === entry.id) || entry, canExport, state.dirty || busy)).join("");
      facts.innerHTML = (output?.facts || []).length && !state.dirty && !busy
        ? `<ul class="release-fact-review" aria-label="事实核对结果">${output.facts.map((fact) => `<li>
          <b>${esc(fact.id)}</b> ${esc(fact.text)}<span class="release-fact-state ${fact.status === "ready" ? "is-ready" : ""}">${esc(factStates[fact.status] || fact.status)}</span>
          ${fact.supports_insight && fact.status === "ready" ? '<span class="release-fact-core">支撑所选卖点</span>' : ""}
          ${fact.localized && fact.localized !== fact.text ? `<small>目标语言表达 · ${esc(fact.localized)}</small>` : ""}
          ${fact.reason ? `<small>${esc(fact.reason)}</small>` : ""}
        </li>`).join("")}</ul>` : "";
      notes.innerHTML = output?.notes?.length && !state.dirty && !busy
        ? `<ul class="release-notes">${output.notes.map((note) => `<li>${esc(note)}</li>`).join("")}</ul>` : "";
      signalStage(!state.chosen ? "unavailable" : busy ? "generating" : state.error ? "error" : state.dirty ? "dirty" : output?.status || "pending");
    }

    function channelCard(channel, canExport, draftStale) {
      const list = (title, rows) => rows?.length ? `<div class="release-channel-list"><h4>${title}</h4><ul>${rows.map((row) => `<li>${esc(row)}</li>`).join("")}</ul></div>` : "";
      const sections = draftStale ? [] : channel.sections || [];
      const sectionHtml = sections.filter((section) => section.text).map((section) => `<div class="release-channel-field">
        <h4>${esc(section.label)}</h4><div${ev.task.market === "JP" ? ' lang="ja"' : ""}>${esc(section.text)}</div>
        ${section.fact_ids?.length ? `<small>商品事实 · ${esc(section.fact_ids.join("、"))}</small>` : ""}
      </div>`).join("");
      return `<article class="release-channel">
        <header><h3>${esc(channel.name)}</h3><p>${esc(channel.goal)}</p></header>
        ${sectionHtml || `<p class="release-channel-placeholder">${esc(channels.find((item) => item.id === channel.id)?.fields || "")}</p>`}
        ${!draftStale ? list("素材准备", channel.assets) + list("人工复核", channel.checks) : ""}
        ${canExport && channel.text ? `<div class="release-channel-actions">
          <button type="button" class="pill-btn" data-release-copy="${esc(channel.id)}">复制渠道稿</button>
          <button type="button" class="pill-btn" data-release-download="${esc(channel.id)}">导出渠道稿</button>
        </div>` : ""}
      </article>`;
    }

    function invalidate() {
      if (state.request) {
        state.request.abort();
        state.request = null;
      }
      state.error = "";
      state.dirty = !!state.output;
      present();
    }

    host.querySelectorAll('input[name="release-insight-choice"]').forEach((option) => {
      option.addEventListener("change", () => {
        state.chosen = insightOptions.find((row) => row.id === option.value);
        updateChoice();
        invalidate();
      });
    });
    input.addEventListener("input", () => {
      if (state.output || state.request || state.error) invalidate();
    });
    $("#release-facts-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!state.chosen || state.request) return;
      const request = new AbortController();
      state.request = request;
      state.error = "";
      present();
      try {
        const response = await fetch("/api/distribution/package", {
          method: "POST", headers: { "Content-Type": "application/json" }, signal: request.signal,
          body: JSON.stringify({
            run_id: ev.run_id, insight_id: state.chosen.id, facts: input.value.trim(),
            use_llm: wb.llmConfigured() && document.getElementById("agent-llm")?.checked !== false,
          }),
        });
        const data = await response.json().catch(() => null);
        if (state.request !== request || !host.isConnected) return;
        if (!response.ok || !data) {
          const detail = typeof data?.detail === "string" ? data.detail : `请求未完成（${response.status}）`;
          throw new Error(detail);
        }
        state.output = data;
        state.dirty = false;
      } catch (error) {
        if (state.request === request && host.isConnected) {
          state.error = `生成渠道稿失败。${error.message}`;
          state.dirty = !!state.output;
        }
      } finally {
        if (state.request === request) {
          state.request = null;
          if (host.isConnected) present();
        }
      }
    });

    cards.addEventListener("click", async (event) => {
      const button = event.target.closest("[data-release-copy], [data-release-download]");
      if (!button || !state.output || state.dirty || state.request) return;
      const channel = state.output.channels.find((item) => item.id === (button.dataset.releaseCopy || button.dataset.releaseDownload));
      if (!channel?.text) return;
      if (button.dataset.releaseDownload) {
        download(channelMarkdown(channel), `Ocean go_${ev.task.market}_${channel.id}.md`);
        return;
      }
      try {
        await navigator.clipboard.writeText(channel.text);
        button.textContent = "已复制";
      } catch {
        status.textContent = "暂时无法访问剪贴板，可以导出渠道稿或手动复制。";
      }
    });
    exportAll.addEventListener("click", () => {
      if (!state.output || state.dirty || state.request) return;
      download(packageMarkdown(state.output, state.chosen), `Ocean go_${ev.task.market}_${ev.run_id}_发布包.md`);
      signalStage("exported");
    });
    updateChoice();
    present();
    return () => state.request?.abort();
  }

  window.workbenchRelease = { available, mount };
})();
