(() => {
  // Each tab is one run recorded with the real model and Zhihu APIs on 12-02; the text below is taken from its trace.
  const scenarios = {
    ecommerce: {
      market: "日本 · 美妆",
      prompt: "我在日本亚马逊卖美妆，文案「烟酰胺美白淡斑精华 30ml，香氛怡人，临床验证 7 天见效，销量第一，送礼首选」，日本站物流要注意什么？",
      tagOne: "目标市场：日本",
      tagTwo: "内容类型：商品页",
      oneTitle: "卖点错位卡",
      oneCopy: "日语评论 8,852 条对照知乎站内讨论：日本更常谈气味香味，国内更常谈效果功效",
      twoTitle: "日语商品页稿",
      twoCopy: "前置性价比与质地，收起功效承诺；引用校验通过",
      threeTitle: "发布前检查",
      threeCopy: "「销量第一」高风险，「美白」「临床验证」需要依据",
      output: "知乎过来人（直答归纳）：日本卖化妆品先确认制造销售方持有药机法许可，上架前走完成分检查、备案和日文标签；FBA 外箱只留一张箱标。",
      stats: "7 次工具调用 · 3 次知乎调用 · 41 处引用 · 用时 13 秒"
    },
    foreign_trade: {
      market: "德国 · B2B 询盘",
      prompt: "我在佛山做小家电出口，德国采购商询价 1,000 台空气炸锅 FOB Shenzhen，要求确认 CE、GS、交期和付款方式。回复草稿只写了「价格优惠，质量第一」。",
      tagOne: "目标市场：德国",
      tagTwo: "内容类型：询盘回复",
      oneTitle: "询盘体检：B 级",
      oneCopy: "问了 5 个方面，草稿只答了价格；报价前还要问清用途、型号、日期、包装和目标价",
      twoTitle: "英文回复稿",
      twoCopy: "写进 FOB Shenzhen、1,000 pcs、CE、GS，没给的交期和价格留待确认",
      threeTitle: "回复完整性检查",
      threeCopy: "「第一」绝对化用语；漏答交期、认证、付款、贸易条款",
      output: "知乎过来人：GS 通常要看工厂生产条件并有定期监督，CE 不少品类可自我声明；OEM 换工厂或型号时，原认证不能直接套用。",
      stats: "7 次工具调用 · 3 次知乎调用 · 35 处引用 · 用时 59 秒"
    },
    gba_life: {
      market: "香港 · 本地推广",
      prompt: "我在深圳开牙科诊所，想吸引港客，文案「进口种植牙 2980 元一颗，无痛微创，院长亲诊，微信预约」，香港顾客最在意什么？",
      tagOne: "目标客群：香港顾客",
      tagTwo: "内容类型：推广帖",
      oneTitle: "香港顾客一侧：证据不足",
      oneCopy: "全网搜索只取到 3 条可用的繁体内容，不足 30 条，没有出错位卡并写明原因",
      twoTitle: "繁体推广帖稿",
      twoCopy: "不加新卖点，只做用语本地化；引用校验通过",
      threeTitle: "发布前检查",
      threeCopy: "「无痛」疗效保证高风险，「进口」需资质；「微信预约」是内地渠道",
      output: "这次证据不够，Ocean go 没有硬给结论：先补香港本地站点的顾客讨论，再决定卖点。知乎经验没有覆盖跨境复诊和售后，报告里列为待补。",
      stats: "7 次工具调用 · 4 次知乎调用 · 3 步降级并写明原因 · 用时 19 秒"
    }
  };

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const tabs = $$(".scenario-tab");
  const dialog = $("#source-dialog");

  function setScenario(key) {
    const item = scenarios[key] || scenarios.ecommerce;
    tabs.forEach((tab) => {
      const selected = tab.dataset.scenario === key;
      tab.classList.toggle("active", selected);
      tab.setAttribute("aria-pressed", String(selected));
    });
    $("#demo-market").textContent = item.market;
    $("#demo-prompt").textContent = item.prompt;
    $("#demo-tag-one").textContent = item.tagOne;
    $("#demo-tag-two").textContent = item.tagTwo;
    $("#result-one-title").textContent = item.oneTitle;
    $("#result-one-copy").textContent = item.oneCopy;
    $("#result-two-title").textContent = item.twoTitle;
    $("#result-two-copy").textContent = item.twoCopy;
    $("#result-three-title").textContent = item.threeTitle;
    $("#result-three-copy").textContent = item.threeCopy;
    $("#demo-output-copy").textContent = item.output;
    $("#demo-stats").textContent = item.stats;
    $("#demo-open").href = `/workbench?scenario=${encodeURIComponent(key)}#agent`;
  }

  tabs.forEach((tab) => tab.addEventListener("click", () => setScenario(tab.dataset.scenario)));
  $$('[data-open-source]').forEach((button) => button.addEventListener("click", () => dialog.showModal()));
  $(".dialog-close").addEventListener("click", () => dialog.close());
  $(".dialog-done").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });

  const menu = $(".main-nav");
  const menuToggle = $(".menu-toggle");
  menuToggle.addEventListener("click", () => {
    const expanded = menuToggle.getAttribute("aria-expanded") === "true";
    menuToggle.setAttribute("aria-expanded", String(!expanded));
    menu.classList.toggle("open", !expanded);
  });
  $$(".main-nav a").forEach((link) => link.addEventListener("click", () => {
    menu.classList.remove("open");
    menuToggle.setAttribute("aria-expanded", "false");
  }));
})();
