/* 检查一段文案：只想先查风险的时候用。贴一段中文商品文案，先看哪些说法到了当地要改，再看当地买家更想听什么。
   一次请求（/api/content/generate）。接上了 AI 写稿时，下面还会给一版照这个方向起草的外文稿。 */
(() => {
  "use strict";
  const O = window.Ocean;
  const esc = O.esc;
  const num = O.num;
  const pct = O.pct;
  const $ = (selector, root = document) => root.querySelector(selector);
  const EXAMPLE = "烟酰胺美白淡斑精华 30ml，临床验证 7 天见效，销量第一，送礼首选，孕妇可用";
  const SEVERITY = { high: ["高", "bad"], medium: ["中", "warn"], low: ["低", ""] };
  const state = { text: "", market: "", category: "", busy: false };

  function mount(host, ctx) {
    const demo = O.demo();
    const catalog = O.state.catalog;
    const recorded = demo ? O.scenario("ecommerce")?.examples?.[0]?.recorded : null;
    const markets = (catalog?.markets || []).filter((row) => !["GLOBAL", "CN"].includes(row.market));
    const scenarioMarkets = O.scenario("ecommerce")?.markets || [];
    const market = state.market || recorded?.market || (scenarioMarkets[0]?.id ?? markets[0]?.market ?? "JP");
    const category = state.category || recorded?.category || (O.scenario("ecommerce")?.subjects?.[0]?.id ?? catalog?.categories?.[0]?.category ?? "beauty");
    host.innerHTML = `<p class="lead">${esc(ctx.cap.summary)}</p>
      <div class="row">
        <label class="field">目标市场<select id="check-market">${O.options((markets.length ? markets : [{ market }]).map((row) => [row.market, O.marketName(row.market)]), market)}</select></label>
        <label class="field">品类<select id="check-category">${O.options((catalog?.categories || []).map((row) => [row.category, O.categoryName(row.category)]), category)}</select></label>
      </div>
      <label class="field">要检查的文案<textarea id="check-text" rows="4" maxlength="4000" placeholder="把准备用的那段中文文案原样贴进来">${esc(state.text || recorded?.product_text || EXAMPLE)}</textarea></label>
      <div class="form-actions"><button type="button" class="primary" id="check-run">${esc(ctx.cap.verb)}</button><button type="button" class="link" id="check-example">填入示例</button><span role="status"></span></div>`;
    const text = $("#check-text", host);
    const status = $('[role="status"]', host);
    if (demo) for (const field of host.querySelectorAll("select, textarea")) { field.readOnly = true; if (field.tagName === "SELECT") field.disabled = true; }
    $("#check-example", host).addEventListener("click", () => { text.value = recorded?.product_text || EXAMPLE; status.textContent = "示例填好了，可以改成你自己的文案再查。"; });
    const run = async () => {
      const body = { market: $("#check-market", host).value, category: $("#check-category", host).value, product_text: text.value.trim(), use_llm: O.ready("llm") };
      if (!body.product_text) { status.textContent = "先贴一段要检查的文案。"; text.focus(); return; }
      if (state.busy) return;
      state.busy = true;
      state.text = body.product_text; state.market = body.market; state.category = body.category;
      const button = $("#check-run", host);
      button.disabled = true;
      status.textContent = "正在检查…";
      try {
        const result = await O.api("/api/content/generate", { body });
        if (!host.isConnected) return;
        status.textContent = "";
        O.panel.fold(`检查的是：${O.clip(body.product_text, 70)}`, "换一段");
        render(result);
      } catch (error) { O.report(error); status.textContent = O.say(error); }
      finally { state.busy = false; if (button.isConnected) button.disabled = false; }
    };
    $("#check-run", host).addEventListener("click", run);
    text.addEventListener("keydown", (event) => { if ((event.ctrlKey || event.metaKey) && event.key === "Enter") { event.preventDefault(); run(); } });
  }

  function render(result) {
    const flags = result.claim_flags || [];
    const strategy = result.strategy || {};
    const high = flags.filter((flag) => flag.severity === "high").length;
    const ledger = {};
    const groups = Object.entries(result.evidence || {});
    for (const [id, group] of groups) (group.quotes || []).forEach((quote, index) => { ledger[`${id}-${index}`] = { id: `${id}-${index}`, kind: "quote", title: `${group.label || ""} · ${group.kind === "pain" ? "差评" : "好评"}原话`, text: quote.text, url: quote.url }; });
    O.run.evidence = ledger;
    const cite = (ids) => { const all = (ids || []).flatMap((id) => (groups.find(([key]) => key === id)?.[1].quotes || []).map((_, index) => `${id}-${index}`)); return all.length ? `<button type="button" class="src" data-cite="${esc(all.join(","))}">原话</button>` : ""; };
    const touched = (strategy.copy_touches_complained_aspects || []).length;
    const lines = (rows, noteOf) => (rows || []).length ? `<ul class="plain">${rows.map((row) => `<li><b>${esc(row.label_zh || row.label)}</b> <span class="small muted">${noteOf(row)}</span> ${cite(row.evidence || (row.insight_id ? [row.insight_id] : []))}</li>`).join("")}</ul>` : '<p class="muted">这一项这次没有内容。</p>';
    const culture = result.culture || {};
    const draft = result.mode === "llm" && result.draft ? result.draft : null;
    const name = result.market_name || O.marketName(result.market);
    O.result.show({
      kicker: `${esc(name)} · ${esc(result.category_name || "")}`,
      title: flags.length ? (high ? `有 ${num(high)} 处说法要先改，一共 ${num(flags.length)} 处要留意` : `有 ${num(flags.length)} 处说法要留意`) : "没有查到要改的说法",
      verdict: (flags.length ? `<ol class="plain risks">${flags.map((flag) => { const [label, tone] = SEVERITY[flag.severity] || ["提示", ""]; return `<li><span class="tag ${tone}">${label}</span><b>${esc(flag.title)}</b>：写的是「<mark>${esc(flag.match)}</mark>」<p class="small">${esc(flag.note)}</p></li>`; }).join("")}</ol>` : '<p>这段文案里的说法没有命中风险规则。发布前还是按目标市场的现行规定人工看一遍。</p>')
        + (touched ? `<p class="note warn">文案强调的方面里，有 ${num(touched)} 个是这个市场抱怨比较多的：${strategy.copy_touches_complained_aspects.map((row) => `${esc(row.label_zh)}（提到的人里 ${pct(row.neg_share)} 在抱怨）`).join("、")}。</p>` : "")
        + `<p class="small muted">${esc(result.claim_caveat || "命中只是提示，不等于违规。")}</p>`,
      primary: { label: "带着这些改法去写一版新稿", onClick: () => {
        O.handoff.offer({ kind: "check_result", label: `${name} · ${O.clip(result.product_text, 30)}`, payload: { market: result.market, market_name: name, category: result.category, category_name: result.category_name,
          product_text: result.product_text, risks: flags.map((flag) => flag.title) } });
        O.go("listing", { accept: "check_result" });
      } },
      sections: [
        { title: "当地买家更想听什么", html: `<h4>放在前面讲</h4>${lines(strategy.lead_with, (row) => `${num(row.pos)} 条好评提到${row.already_in_copy ? " · 文案里已经讲了" : ""}`)}
          <h4>补上这些</h4>${lines(strategy.add_points, (row) => `${esc(name)} ${pct(row.overseas_share)}，国内 ${pct(row.domestic_share)} 提到${row.in_copy ? " · 文案里已经讲了" : " · 文案里还没讲"}`)}
          <h4>要回应的抱怨</h4>${lines(strategy.address_pain_points, (row) => `${num(row.rows)} 条 · ${pct(row.share)}`)}
          <h4>少讲这些</h4>${lines(strategy.de_emphasize, (row) => `国内 ${pct(row.domestic_share)}，${esc(name)}只有 ${pct(row.overseas_share)} 提到${row.in_copy ? " · 文案里讲了" : ""}`)}
          ${(strategy.must_answer || []).length ? `<h4>要先回答的问题</h4><ul class="plain">${strategy.must_answer.map((row) => `<li>${esc(typeof row === "string" ? row : row.text || row.title || "")}</li>`).join("")}</ul>` : ""}` },
        (culture.status === "ok" && (culture.norms || []).length) ? { title: "当地的表达习惯", note: `${esc(culture.market_norms_total || "")} 条里和这篇文案有关的几条`, fold: true, html: `<ul class="plain">${culture.norms.map((norm) => `<li><span class="tag">${esc(norm.topic_zh || "")}</span> ${esc(norm.norm)}</li>`).join("")}</ul><p class="small muted">${esc(culture.source || "")}</p>` } : null,
        draft ? { title: "照这个方向起草的一版", note: draft.notes ? esc(O.clip(draft.notes, 60)) : "", fold: true, html: `<div class="paper"><b>${esc(draft.title || "")}</b><ul class="plain">${(draft.bullets || []).map((row) => `<li>${esc(row)}</li>`).join("")}</ul><p>${esc(draft.description || "")}</p><p class="small">${(draft.hashtags || []).map((tag) => `#${esc(String(tag).replace(/^#/, ""))}`).join(" ")}</p></div>
          <div class="form-actions"><button type="button" class="ghost" id="check-copy-draft">复制这一版</button></div>`, mount: (node) => $("#check-copy-draft", node)?.addEventListener("click", (event) => O.copy([draft.title, ...(draft.bullets || []), draft.description, (draft.hashtags || []).map((tag) => `#${String(tag).replace(/^#/, "")}`).join(" ")].filter(Boolean).join("\n"), event.currentTarget)) } : null,
        { title: "依据：买家原话", note: `${num(groups.length)} 组`, fold: true, html: groups.map(([id, group]) => `<p class="small"><b>${esc(group.label || id)}</b> · ${num(group.rows)} 条 ${cite([id])}</p>`).join("") || '<p class="muted">没有带原话过来。</p>' },
      ],
      next: [{ label: "换一段再查", onClick: () => { O.panel.unfold(); O.result.hide(); } }, { label: "直接写一版完整的商品页稿", onClick: () => O.go("listing") }],
    });
    O.debug.add("命中的规则", `<dl class="kv">${flags.map((flag) => `<dt>${esc(flag.rule_id || "")}</dt><dd>${esc(flag.title)} · ${esc(flag.severity)} · 命中「${esc(flag.match)}」（${esc(flag.matched_language || "")}）<br><span class="small muted">${esc(flag.caveat || "")}</span></dd>`).join("") || "<dt>无</dt><dd>没有命中任何规则</dd>"}</dl>`);
    O.debug.add("这次怎么跑的", `<dl class="kv"><dt>方式</dt><dd>${result.mode === "llm" ? "AI 写稿" : "中文策略稿（没接 AI 写稿，不出外文稿）"}</dd><dt>模型</dt><dd>${esc(result.llm?.model || "—")}${result.llm?.base_url ? ` · ${esc(result.llm.base_url)}` : ""}</dd>
      <dt>模板说明</dt><dd>${esc(result.template?.note || "")}</dd><dt>耗时</dt><dd>${num(result.seconds)} 秒</dd></dl>
      ${result.validation ? `<p class="small">输出校验：${esc(JSON.stringify(result.validation))}</p>` : ""}`);
    O.debug.add("用到的规范编号", `<ul class="plain small">${(culture.norms || []).map((norm) => `<li>${esc(norm.norm_id || "")} · ${esc(norm.topic || "")}</li>`).join("")}</ul>`);
  }

  O.capability("copy-check", { mount });
})();
