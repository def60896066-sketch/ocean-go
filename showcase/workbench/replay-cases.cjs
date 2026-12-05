function clean(text) {
  return String(text || "").replace(/\[[\w:,，、\s-]+\]/g, "").replace(/\s+/g, " ").trim();
}

function makeCase(trace, { id, title, listed = true, research, result, evidenceIds, fullRecord = true }) {
  if (!trace.validation.ok) throw new Error(`Invalid replay: ${trace.run_id}`);
  const question = trace.task.question;
  const summary = trace.report?.sections.find(section => section.id === "summary")?.paragraphs ?? [];
  const outcome = result ?? { title: clean(summary[0]?.text), next: clean(summary[1]?.text) };
  const rows = new Map(trace.evidence.map(row => [row.id, row]));
  const ids = evidenceIds ?? summary.slice(0, 2).flatMap(paragraph => paragraph.cites);
  const evidence = [...new Set(ids)].map(key => {
    const row = rows.get(key);
    if (!row) throw new Error(`Missing replay evidence: ${trace.run_id}/${key}`);
    return { title: row.title, text: row.text, source: row.source, url: row.url };
  }).slice(0, 4);
  return {
    id, title, listed, runId: trace.run_id, date: trace.started_at.slice(0, 10), seconds: Math.round(trace.seconds),
    question, evidence, fullRecord, result: outcome,
    chapters: [
      { title: "收到任务", text: question },
      { title: "查找依据", text: research },
      { title: "给出建议", text: outcome.next || outcome.title },
    ],
  };
}

module.exports = function buildReplayCases(read) {
  const serum = read("research").trace;
  const trade = read("research-trade").trace;
  const kindle = read("replay-kindle");
  const original = read("traces");
  const study = serum.views.research;
  const focus = study.findings.find(row => row.aspect === study.recommendation.aspect);
  const qualification = trade.views.research;
  return [
    makeCase(serum, {
      id: "serum", title: "日本面部精华",
      research: `筛出 ${study.scope_rows} 条同类历史评论，其中 ${focus.mentions} 条提到${focus.label}。`,
      result: { title: study.recommendation.title, next: study.recommendation.next + "。" },
      evidenceIds: [focus.evidence_id, ...study.findings.filter(row => row.aspect !== focus.aspect).slice(0, 1).map(row => row.evidence_id)],
    }),
    makeCase(kindle, {
      id: "kindle", title: "Kindle Paperwhite", fullRecord: false,
      research: `按型号找到 ${kindle.sourceCount} 条来源，其中 ${kindle.localLanguageCount} 条为日语。本次摘要未回答屏幕体验和便携性哪项更重要。`,
      result: { title: "先补能比较屏幕与便携性的日本买家反馈", next: kindle.finding.next },
      evidenceIds: kindle.evidence.map(row => row.id),
    }),
    makeCase(trade, {
      id: "trade", title: "德国空气炸锅询盘",
      research: "询盘写明 1,000 台和 FOB Shenzhen，型号规格和所需到货日期还未明确。",
      result: { title: qualification.grade_label, next: "回复确认已收到数量和贸易条款，优先追问型号规格和交货时间。" },
      evidenceIds: [...qualification.requirements.slice(0, 2), ...qualification.clarifications.slice(0, 2)].map(row => row.id),
    }),
    makeCase(original.gba_life, {
      id: "hong-kong", title: "香港推广文案",
      research: "找到了 3 条可用繁体内容，样本太少，无法判断香港顾客最看重的卖点。",
      result: { title: "先补香港本地反馈，再定推广卖点", next: "原稿里的保证性表述应先复核，并准备来源与资质证明。" },
      evidenceIds: ["STEP-market_signals", "RULE-treatment_guarantee", "RULE-origin_credential"],
    }),
    makeCase(original.ecommerce, {
      id: "listing", title: "日本商品页诊断", listed: false,
      research: "对照日语评论与知乎讨论，查看选购关注点，并检查商品页上的宣称风险。",
    }),
    makeCase(original.foreign_trade, {
      id: "buyer-reply", title: "德国采购商回复", listed: false,
      research: "核对采购商问到的条件与原回复，用当地公开资料补充背景。",
    }),
  ];
};
