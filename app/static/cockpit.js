/* Ocean go workbench, cockpit layer. app.js owns the data, the API calls and the text of every view; this file only
   arranges the home view around what app.js renders. It reads app.js's output from the DOM and never rewrites it:
     - body state: agent-idle / agent-running / agent-done / agent-failed, from #agent-run and #agent-report
     - the isometric hero: where each hotspot sits, and whether its node is running, done, degraded or skipped
     - the three stages and their links to the result, with secondary tools recorded in the log
     - the dark readout in the inspector: the clock while running, then what the run produced
     - the run log: one line per step with the newest open; a step and its node point at each other */
(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const body = document.body;
  const hero = $("#hero");
  const heroWrap = $(".hero-wrap");
  const report = $("#agent-report");
  const steps = $("#agent-steps");
  const runButton = $("#agent-run");
  const ask = $("#ask");
  const readout = $("#readout");
  if (![hero, heroWrap, report, steps, runButton, ask, readout].every(Boolean)) return;
  const idleReport = report.innerHTML;  // what the page says before any run; 「再跑一个」 puts it back
  const idleSteps = steps.innerHTML;
  const stepsCard = $(".steps-card");
  const flowButtons = $$(".flow-step");
  const contexts = {
    ecommerce: { label: "跨境电商", title: "创建内容任务", hint: "贴上商品文案或描述你的上新任务。市场和品类可由任务识别，也可手动选择。" },
    foreign_trade: { label: "外贸询盘", title: "处理外贸询盘", hint: "贴上买家的来信和已有回复，核对规格、认证与交期，整理需要确认的信息。" },
    gba_life: { label: "港客内容", title: "准备港客推广内容", hint: "贴上服务介绍和商家已确认的信息，生成面向香港顾客的繁体推广稿。" },
  };
  const mainFlow = [
    ["用户洞察", "打开用户原话，挑出一个值得先讲的卖点。"],
    ["内容生产", "用已确认的商品事实写本地语言稿。"],
    ["分发辅助", "按渠道预览、检查并导出发布稿。"],
  ];
  const auxiliaryFlows = {
    foreign_trade: [["理解询盘", "结合采购信号和买家来信，找出需要核对的问题。"], ["准备回信", "生成英文回复，查看双语对照与风险提示。"], ["准备跟进", "根据客户反馈选择下一封信。"]],
    gba_life: [["了解港客", "查看港客对收费、预约和服务的关注。"], ["准备推广稿", "核对服务信息，修改繁体说法。"], ["检查渠道", "查看发布前检查及平台建议。"]],
  };

  const IMG_W = 1648;
  const IMG_H = 954;
  const STEP_STATES = ["running", "ok", "degraded", "skipped", "error"];
  // Which tools feed which stage of the strip, and which nodes of the hero they light up.
  const STAGES = [
    { id: "listen", tools: ["market_insight", "market_signals"], nodes: ["overseas"] },
    { id: "mirror", tools: ["mismatch_card", "inquiry_gap"], nodes: ["hub", "domestic"] },
    { id: "copy", tools: ["claim_check", "culture_norms", "localize_copy"], nodes: ["guard", "copy"] },
    { id: "ask", tools: ["ask_veterans"], nodes: ["zhihu"] },
    { id: "send", tools: ["distribution_plan"], nodes: ["dist"] },
  ];
  const toolsOfNode = (node) => STAGES.filter((s) => s.nodes.includes(node)).flatMap((s) => s.tools);
  const nodesOfTool = (tool) => STAGES.filter((s) => s.tools.includes(tool)).flatMap((s) => s.nodes);
  const combine = (list) => (list.includes("running") ? "running" : ["error", "degraded", "ok", "skipped"].find((s) => list.includes(s)) || "");
  const NODE_CLASS = { ok: "done", running: "active" };

  let state = "";
  let runId = "";
  let trace = null;
  let lastStatuses = {};
  let lastReadout = "";
  let releaseStatus = "";
  readout.innerHTML = '<div class="readout-inner"></div>';

  /* ---------- state ---------- */
  function detect() {
    if (runButton.disabled) return "running";
    if ($(".report-section", report)) return "done";
    if ($(".notice, .error", report)) return "failed";
    return "idle";
  }

  function enter(next) {
    state = next;
    body.classList.remove("agent-idle", "agent-running", "agent-done", "agent-failed");
    body.classList.add(`agent-${next}`);
    if (next !== "done") { runId = ""; trace = null; releaseStatus = ""; }
    if (next === "running") ask.classList.remove("open");
    // Once there is a report to read, the run log folds to its title: the audit card and what to do next come into view.
    const foldable = next === "done" || next === "failed";
    stepsCard.classList.toggle("foldable", foldable);
    stepsCard.classList.toggle("collapsed", foldable);
    $("#steps-head").setAttribute("aria-expanded", String(!foldable));
    if (next === "done") {
      const id = ($("#agent-audit code") || {}).textContent || "";
      if (id !== runId) { runId = /^[0-9A-Za-z-]+$/.test(id) ? id : ""; trace = null; if (runId) loadTrace(runId); }
    }
  }

  async function loadTrace(id) {
    try {
      const response = await fetch(`/api/agent/runs/${encodeURIComponent(id)}`);
      if (!response.ok) throw new Error(String(response.status));
      const data = await response.json();
      if (runId === id) trace = data;
    } catch { /* the readout then shows what the page itself has */ }
    if (runId === id && state === "done") { renderReadout(); syncFlow(); }
  }

  function sync() {
    const next = detect();
    if (next !== state) enter(next);
    syncPeek();
    syncNodes();
    syncFlow();
    syncOpen();
    renderReadout();
  }

  /* ---------- hero: the picture underneath, hotspots on top ---------- */
  // object-fit: contain may leave the picture narrower or shorter than its box; move every hotspot by that margin.
  function place() {
    const box = hero.getBoundingClientRect();
    if (!box.width || !box.height) return;
    const scale = Math.min(box.width / IMG_W, box.height / IMG_H);
    hero.style.setProperty("--ox", `${((box.width - IMG_W * scale) / 2).toFixed(1)}px`);
    hero.style.setProperty("--oy", `${((box.height - IMG_H * scale) / 2).toFixed(1)}px`);
  }

  // Large on the canvas while idle or running; it shrinks into the readout once there is a report to read.
  function placeHero() {
    const map = state === "done" ? $(".readout-map", readout) : null;
    const target = map || heroWrap;
    if (hero.parentElement !== target) target.appendChild(hero);
    hero.classList.toggle("mini", !!map);
    place();
  }

  function toolStatuses() {
    const out = {};
    for (const el of $$(".step[data-tool]", steps)) {
      const status = STEP_STATES.find((c) => el.classList.contains(c));
      if (status) out[el.dataset.tool] = status;  // a second call to the same tool is the one that counts
    }
    return out;
  }

  function syncNodes() {
    const statuses = toolStatuses();
    const nodeStatus = {};
    for (const stage of STAGES) {
      const status = combine(stage.tools.map((t) => statuses[t]).filter(Boolean));
      const chip = $(`.stage[data-stage="${stage.id}"]`);
      if (chip) {
        chip.classList.remove(...STEP_STATES);
        if (status) chip.classList.add(status);
      }
      if (status) for (const node of stage.nodes) nodeStatus[node] = status;
    }
    const thinking = state === "running" && !Object.values(statuses).includes("running");  // planning, writing, validating
    for (const spot of $$(".hotspot[data-node]", hero)) {
      spot.classList.remove("done", "active", "degraded", "skipped", "error");
      let next = nodeStatus[spot.dataset.node] || "";
      if (spot.dataset.node === "hub" && thinking) next = "running";
      if (next) spot.classList.add(NODE_CLASS[next] || next);  // a finished step is "done" on the hero, a running one "active"
    }
    // A step that finished sends its evidence to the hub: one small dot, nothing more.
    for (const [tool, status] of Object.entries(statuses)) {
      if (lastStatuses[tool] && lastStatuses[tool] !== status && status !== "running") flow(nodesOfTool(tool));
    }
    lastStatuses = statuses;
    // The three cylinders at the front are the scenarios; they follow the pills in the ask panel.
    const on = $("#agent-scenarios button.on");
    for (const spot of $$(".hotspot.scenario", hero)) {
      const button = $(`#agent-scenarios button[data-scenario="${spot.dataset.scenario}"]`);
      const label = button ? button.textContent.trim() : "";
      const verb = button && button.querySelector("b") ? button.querySelector("b").textContent : label;
      $("b", spot).textContent = verb || label;
      $("small", spot).textContent = verb ? label.slice(verb.length).trim() : "";
      spot.setAttribute("aria-label", `${verb || label} 场景`);
      spot.classList.toggle("on", !!on && on.dataset.scenario === spot.dataset.scenario);
    }
  }

  function flowTools(stage) {
    const tools = STAGES.find((entry) => entry.id === stage).tools;
    return stage === "listen" && $("#agent-scenarios button.on")?.dataset.scenario === "foreign_trade" ? [...tools, "inquiry_gap"] : tools;
  }

  const stageStates = {
    running: "进行中", ok: "已完成", current: "待生成", ready: "待审核", waiting: "待准备",
    degraded: "需补资料", error: "查看执行问题", skipped: "本次跳过",
  };

  function releaseStages() {
    const insight = $("#release-insight input[name=release-insight-choice]") ? "ok" : "degraded";
    if (insight === "degraded") return [insight, "waiting", "waiting"];
    if (releaseStatus === "ready_for_review") return [insight, "ok", "ready"];
    if (releaseStatus === "exported") return [insight, "ok", "ok"];
    const production = {
      generating: "running",
      needs_facts: "degraded",
      needs_localization: "degraded",
      needs_review: "degraded",
      error: "error",
    }[releaseStatus] || "current";
    return [insight, production, "waiting"];
  }

  function syncFlow() {
    const selected = $("#agent-scenarios button.on");
    const selectedId = selected?.dataset.scenario || "ecommerce";
    const context = contexts[selectedId] || contexts.ecommerce;
    $("#workbench-scene-name").textContent = context.label;
    $("#workbench-task-title").textContent = context.title;
    $("#workbench-task-context").textContent = window.researchDemo
      ? "展示任务已填好，点「开始分析」即可体验。" : context.hint;
    for (const button of $$("[data-open-scenario]")) {
      const id = button.dataset.openScenario;
      button.disabled = !$(`#agent-scenarios button[data-scenario="${id}"]`);
      button.setAttribute("aria-pressed", String(id === selectedId));
    }
    for (const button of $$("[data-launch]")) button.disabled = !$("#agent-scenarios [data-scenario=ecommerce]");
    const definitions = auxiliaryFlows[trace?.task?.scenario || selectedId] || mainFlow;
    const statuses = toolStatuses();
    const releaseVisible = state === "done" && !!$("#release-insight");
    const releaseProgress = releaseVisible ? releaseStages() : null;
    flowButtons.forEach((button, index) => {
      const tools = flowTools(button.dataset.stage);
      const available = tools.some((tool) => statuses[tool]);
      const status = combine(tools.map((tool) => statuses[tool]).filter(Boolean));
      const target = $(`#release-${button.dataset.flowSection}`);
      const [title, description] = definitions[index];
      $("b", button).textContent = title;
      $("small", button).textContent = description;
      const visibleStatus = releaseProgress?.[index] ?? status;
      button.dataset.status = visibleStatus;
      const stateLabel = stageStates[visibleStatus] || "";
      $(".flow-state", button).textContent = releaseVisible ? stateLabel : "";
      button.setAttribute("aria-label", [title, description, stateLabel].filter(Boolean).join("。"));
      button.disabled = state === "done" ? !target : state !== "running" || !available;
    });
  }

  function flow(nodes) {
    if (hero.classList.contains("mini") || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const hub = $('.hotspot[data-node="hub"]', hero);
    if (!hub) return;
    const box = hero.getBoundingClientRect();
    const at = (el) => { const r = el.getBoundingClientRect(); return { x: r.left - box.left + r.width / 2, y: r.top - box.top + r.height / 2 }; };
    const to = at(hub);
    for (const node of nodes) {
      const el = node === "hub" ? null : $(`.hotspot[data-node="${node}"]`, hero);
      if (!el) continue;
      const from = at(el);
      const dot = document.createElement("i");
      dot.className = "flow-dot";
      hero.appendChild(dot);
      dot.animate([{ transform: `translate(${from.x}px, ${from.y}px)`, opacity: 0 }, { opacity: 1, offset: 0.2 }, { transform: `translate(${to.x}px, ${to.y}px)`, opacity: 0 }], { duration: 900, easing: "cubic-bezier(.4, 0, .2, 1)" }).onfinish = () => dot.remove();
    }
  }

  function pointAt(nodes) {
    const spots = nodes.map((node) => $(`.hotspot[data-node="${node}"]`, hero)).filter(Boolean);
    for (const spot of spots) spot.classList.add("selected");
    setTimeout(() => spots.forEach((spot) => spot.classList.remove("selected")), 1800);
  }

  /* ---------- stage strip and run log ---------- */
  function syncOpen() {
    if (state !== "running") return;
    const list = $$(".step[data-tool]", steps);
    const latest = $(".step.running", steps) || list[list.length - 1];
    for (const el of list) el.classList.toggle("open", el === latest);
  }

  // Scroll inside a panel without dragging the page along, the way scrollIntoView would.
  function reveal(scroller, element) {
    const top = element.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
    scroller.scrollTo({ top: Math.max(0, top - 8), behavior: "smooth" });
  }

  function showStep(tools) {
    const step = $$(".step[data-tool]", steps).find((el) => tools.includes(el.dataset.tool));
    if (!step) return;  // nothing has run for this part yet; the label on hover is the explanation
    step.classList.add("open");
    reveal(steps, step);
    const inspector = $(".inspector");
    if (inspector.scrollHeight > inspector.clientHeight) reveal(inspector, stepsCard);
    else if (matchMedia("(max-width: 1180px)").matches) stepsCard.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
    step.classList.remove("flash");
    void step.offsetWidth;
    step.classList.add("flash");
  }

  /* ---------- the ask panel: one line once a run has started ---------- */
  function syncPeek() {
    const on = $("#agent-scenarios button.on");
    $("#peek-scenario").textContent = contexts[on?.dataset.scenario]?.label || "";
    const copy = $("#agent-copy");
    const copyText = copy ? copy.value.trim() : "";  // a task that is only a pasted copy shows the start of it
    $("#peek-task").textContent = $("#agent-task").value.trim() || (copyText ? `文案：${copyText.slice(0, 60)}${copyText.length > 60 ? "…" : ""}` : "还没有写任务");
    const open = ask.classList.contains("open");
    $("#ask-toggle").textContent = open ? "收起" : "展开";
    $("#ask-toggle").setAttribute("aria-expanded", String(open));
  }

  /* ---------- readout ---------- */
  function renderReadout() {
    const show = state === "running" || state === "done";
    readout.hidden = !show;
    if (show) {
      const html = state === "running" ? runningHtml() : doneHtml();
      if (html !== lastReadout) {
        const mapWasOpen = $(".readout-details", readout)?.open;
        $(".readout-inner", readout).innerHTML = html;
        if (mapWasOpen && $(".readout-details", readout)) $(".readout-details", readout).open = true;
        lastReadout = html;
      }
    } else {
      lastReadout = "";
    }
    placeHero();
  }

  function runningHtml() {
    const list = $$(".step[data-tool]", steps);
    const finished = list.filter((el) => !el.classList.contains("running"));
    const zhihu = finished.filter((el) => $(".pill.zhihu", el)).length;
    const soft = finished.filter((el) => ["degraded", "skipped", "error"].some((c) => el.classList.contains(c))).map((el) => $(".head", el).firstChild.textContent.trim());
    const clock = ($("#agent-clock").textContent || "").replace("s", "") || "0.0";
    return `<div class="readout-head"><h3>运行中</h3><span class="pill-on-dark">${list.length} 步</span></div>
      <p class="readout-sub">${esc($("#agent-brain").textContent)}</p>
      <div class="clock">${esc(clock)}<small>s</small></div>
      <p class="readout-sub">已完成 ${finished.length} 步${zhihu ? `，其中 ${zhihu} 步涉及知乎能力` : ""}</p>
      ${soft.length ? `<div class="readout-foot">降级或跳过：${esc(soft.join("、"))}</div>` : ""}`;
  }

  function numbers() {
    const stats = (trace && trace.stats) || {};
    if (stats.citations !== undefined) return { citations: stats.citations, evidence: stats.evidence, toolCalls: stats.tool_calls, zhihuCalls: stats.zhihu_calls, seconds: trace.seconds };
    const text = ($("#agent-report > .notice") || {}).textContent || "";  // no trace within reach: read the summary line app.js wrote
    const m = text.match(/(\d+) 处引用\s*\/\s*(\d+) 条证据\s*·\s*(\d+) (?:个工具步骤|次工具调用)(?:（其中 (\d+) (?:个涉及知乎能力|个步骤涉及知乎能力|次用到知乎能力)）)?\s*·\s*([\d.]+)s/);
    return m ? { citations: +m[1], evidence: +m[2], toolCalls: +m[3], zhihuCalls: m[4] ? +m[4] : 0, seconds: m[5] } : {};
  }

  function doneHtml() {
    const n = numbers();
    const task = (trace && trace.task) || {};
    const validation = trace && trace.validation;
    const kpi = (value, label) => (value === undefined || value === null ? "" : `<div><div class="v">${esc(value)}</div><div class="l">${esc(label)}</div></div>`);
    const title = task.scenario_name ? `${task.scenario_name} · ${task.market_name} · ${task.category_name}` : "";
    const writer = !trace ? "" : trace.report.writer === "llm" ? `大模型撰写${trace.llm.model ? `（${trace.llm.model}）` : ""}` : "模板撰写，每句话都由工具结果生成";
    return `<div class="readout-head"><h3>本次运行</h3>${validation ? `<span class="pill-on-dark ${validation.ok ? "ok" : "bad"}">${validation.ok ? "引用校验通过" : "校验未通过"}</span>` : ""}</div>
      <p class="readout-sub">${esc(title)}</p>
      <div class="readout-grid">${kpi(n.citations, "处引用")}${kpi(n.evidence, "条证据")}${kpi(n.toolCalls, "次工具调用")}${kpi(n.seconds === undefined ? undefined : `${n.seconds}s`, "耗时")}</div>
      ${(validation || writer || n.zhihuCalls) ? `<div class="readout-foot">${validation ? `${validation.resolved}/${validation.citations} 个引用可回溯` : ""}${validation && writer ? " · " : ""}${esc(writer)}${n.zhihuCalls ? ` · ${n.zhihuCalls} 个步骤涉及知乎能力` : ""}</div>` : ""}
      <details class="readout-details"><summary>查看工具运行图</summary><div class="readout-map"></div></details>
      <div class="readout-actions"><button type="button" class="ro-btn" id="ro-rerun" title="表单里是这次运行的输入；再跑一次会重新调用大模型">原样再跑一次</button><button type="button" class="ro-btn solid" id="ro-new">再跑一个</button></div>`;
  }

  /* ---------- after a run: the same inputs again, or a fresh task with the scenario and the market kept ---------- */
  function newTask() {
    if (!window.workbench.resetDemoTask()) {
      for (const selector of ["#agent-task", "#agent-copy", "#agent-inquiry", "#agent-question", "#agent-facts"]) { const el = $(selector); if (el) el.value = ""; }
    }
    $("#paste-hint")?.classList.remove("shown");
    report.innerHTML = idleReport;
    steps.innerHTML = idleSteps;
    $("#agent-audit").innerHTML = "";
    ask.classList.add("open");
    sync();
    const first = $(".pane:not([hidden]) textarea, .pane:not([hidden]) input");
    if (first) first.focus();
  }

  readout.addEventListener("click", (event) => {
    if (event.target.closest("#ro-new")) newTask();
    else if (event.target.closest("#ro-rerun") && !runButton.disabled) runButton.click();
  });
  // The run log's title folds and unfolds it once a run is over.
  const fold = () => {
    if (!stepsCard.classList.contains("foldable")) return;
    stepsCard.classList.toggle("collapsed");
    $("#steps-head").setAttribute("aria-expanded", String(!stepsCard.classList.contains("collapsed")));
  };
  $("#steps-head").addEventListener("click", fold);
  $("#steps-head").addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); fold(); } });

  /* ---------- wiring ---------- */
  const scrollBehavior = () => matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth";
  const scenarioPill = (id) => $(`#agent-scenarios button[data-scenario="${id}"]`);
  function pickScenario(id) {
    const pill = scenarioPill(id);
    if (!pill) return false;
    if (!pill.classList.contains("on")) pill.click();
    return true;
  }

  function focusTask(selector) {
    ask.classList.add("open");
    syncPeek();
    syncFlow();
    const field = $(selector);
    if (!field) return;
    field.focus({ preventScroll: true });
    if (matchMedia("(max-width: 1180px)").matches) ask.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
  }

  $(".launch-actions").addEventListener("click", (event) => {
    const button = event.target.closest("[data-launch]");
    if (!button || runButton.disabled || !pickScenario("ecommerce")) return;
    if (button.dataset.launch === "example") {
      const sample = $("#agent-examples [data-example='0']");
      if (sample) {
        sample.click();
        runButton.click();
      }
      return;
    }
    window.workbench.startOwnCopy();
    focusTask("#agent-copy");
  });

  $(".supporting-grid").addEventListener("click", (event) => {
    const button = event.target.closest("[data-open-scenario]");
    if (!button || runButton.disabled || !pickScenario(button.dataset.openScenario)) return;
    $("#input-modes [data-mode=line]").click();
    focusTask("#agent-task");
  });

  $("#agent-scenarios").addEventListener("click", () => {
    const picker = $(".scenario-picker");
    if (picker?.open) {
      picker.open = false;
      $("summary", picker).focus({ preventScroll: true });
    }
    syncFlow();
  });

  const toolsMenu = $(".rail-more");
  $("#tabs").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-view]");
    if (!button || !toolsMenu.open) return;
    toolsMenu.open = false;
    if (toolsMenu.contains(button)) $("summary", toolsMenu).focus({ preventScroll: true });
  });
  document.addEventListener("click", (event) => {
    if (!toolsMenu.contains(event.target)) toolsMenu.open = false;
  });
  toolsMenu.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !toolsMenu.open) return;
    toolsMenu.open = false;
    $("summary", toolsMenu).focus();
  });

  hero.addEventListener("click", (event) => {
    const spot = event.target.closest(".hotspot");
    if (!spot) return;
    if (spot.dataset.scenario) {
      const button = $(`#agent-scenarios button[data-scenario="${spot.dataset.scenario}"]`);
      if (button) button.click();
      return;
    }
    showStep(toolsOfNode(spot.dataset.node));
  });

  for (const chip of flowButtons) {
    const stage = STAGES.find((entry) => entry.id === chip.dataset.stage);
    chip.addEventListener("mouseenter", () => { if (state === "running" && !chip.disabled) pointAt(stage.nodes); });
    chip.addEventListener("focus", () => { if (state === "running" && !chip.disabled) pointAt(stage.nodes); });
    chip.addEventListener("click", () => {
      const target = $(`#release-${chip.dataset.flowSection}`);
      if (state === "done" && target) {
        target.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
        const heading = target.querySelector("h3, h2");
        if (heading) {
          heading.setAttribute("tabindex", "-1");
          heading.focus({ preventScroll: true });
        }
        return;
      }
      showStep(flowTools(chip.dataset.stage));
    });
  }

  steps.addEventListener("click", (event) => {
    const head = event.target.closest(".step:not(.meta) > .head");
    if (!head) return;
    head.parentElement.classList.toggle("open");
    pointAt(nodesOfTool(head.parentElement.dataset.tool));
  });

  $("#ask-toggle").addEventListener("click", () => { if (state !== "running") { ask.classList.toggle("open"); syncPeek(); } });
  // The evidence drawer explains the report on screen; leaving the home view puts it away.
  $("#tabs").addEventListener("click", () => { if ($("#drawer.open")) $("#drawer-close").click(); });

  document.addEventListener("workbench:release-state", (event) => {
    releaseStatus = event.detail?.status || "";
    syncFlow();
  });

  const task = $("#agent-task");
  const grow = () => { if (!state || state === "idle") { task.style.height = "auto"; task.style.height = `${Math.min(task.scrollHeight, 280)}px`; } };
  task.addEventListener("input", () => { grow(); syncPeek(); });
  $("#pane-paste").addEventListener("input", syncPeek);
  task.addEventListener("keydown", (event) => { if ((event.ctrlKey || event.metaKey) && event.key === "Enter") { event.preventDefault(); if (!runButton.disabled) runButton.click(); } });

  const watch = (target, options) => new MutationObserver(sync).observe(target, options);
  watch(report, { childList: true, subtree: true, characterData: true });
  watch(steps, { childList: true, subtree: true, characterData: true });
  watch($("#result"), { childList: true });
  watch($("#agent-scenarios"), { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
  new MutationObserver(sync).observe(runButton, { attributes: true, attributeFilter: ["disabled"] });
  new ResizeObserver(place).observe(hero);
  // The toolbar row comes and goes and wraps on narrow screens; the rail and the inspector sit below whatever the chrome measures.
  const chrome = $(".chrome");
  const fitChrome = () => body.style.setProperty("--chrome-h", `${chrome.offsetHeight}px`);
  new ResizeObserver(fitChrome).observe(chrome);
  fitChrome();
  addEventListener("resize", place);

  grow();
  sync();
})();
