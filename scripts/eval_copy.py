"""评测 E1 与 E3'：以错位卡为条件的改写，和不给证据的直接改写，差在哪；改写稿里的引用是不是真的支撑那句话。

    python scripts/eval_copy.py run    [--tag v2] [--only N,N] [--judge-model qwen3.8-max-0902]   逐条跑，追加到 build/eval/copy_runs[_tag].jsonl
    python scripts/eval_copy.py report [--tag v2]                                               汇总成 build/eval/copy_report[_tag].json

基线（--tag 不填）是 2026-12-01 改进前的代码跑的；v2 是加了「好评·方面」证据和「待补事实」之后。两份都留着，对比见
docs/评测与迭代_20261201.md。直接改写一路两次用的是同一个提示词和模型，只有缓存命中与否的差别。

每一条用例是卖货场景里一个有评论库的市场、一个品类、一段中文卖家文案。两路用同一个模型（.env 里配的那个）：

  条件化  content.generate(use_llm=True)：模型拿到错位卡、内容策略、评论证据、宣称规则、文化提示，并过引用校验，
          不过就带着问题重写一次，再不过退回模板（退回的算失败，不剔除）。
  直接    同一个模型，只给中文文案和目标语言，要同样字段的 JSON。不给证据、不给规则、不校验。

程序算的指标（两路同一把尺子）：
  处理率      v2 起：在意点要么写进了稿子，要么列进了 to_confirm（原文案没写，等卖家补事实），两者之和占比。
  覆盖率      策略要求前置或补上的在意点（目标市场评论里的高频维度 + 只有海外在意的维度），稿子里用目标语言的
              维度词典检出了几个。注意：策略和尺子出自同一份词典，这一项天然偏向条件化，只能说明「照做了没有」。
  收起执行    原文案在强调、但只有国内在意的维度，稿子里还在不在。
  宣称风险    稿子在通用宣称规则（中英日德法西六种写法）上命中的高、中风险条数；原文案里的高风险词有没有带进稿子。
  语言        content._language_problems；日语另查从中文原样搬来的汉字词（本地日语评论词对表）。

模型评审（E3'，评审模型和写稿模型不是同一家）：
  支撑度      条件化稿子里每一句带引用的话，评审看引用的证据（簇标签 + 两条原话）后判：支撑 / 部分支撑 / 不支撑。
  编造        两路稿子的每一句，评审对照原文案判：有没有说出原文案没有的关于这件商品的事实（规格、功能、配件、认证、数字）。
评审是模型判断，不是人工标注；用例 20 条，样本小，只用来看方向。人工盲评偏好率（方案 §7 E1 的第二把尺子）没有做。
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import content  # noqa: E402
from app.config import BUILD_DIR, MARKETS, RULES_DIR, Settings  # noqa: E402
from app.llm import LLMClient, LLMError  # noqa: E402
from app.rule_engine import ClaimRuleEngine  # noqa: E402
from app.store import Store  # noqa: E402

OUT = BUILD_DIR / "eval"
RUNS = OUT / "copy_runs.jsonl"  # replaced by --tag
CLAIMS = ClaimRuleEngine(RULES_DIR / "claims_rules.yaml")

# 20 条：5 个有评论库的市场 × 4 个品类。文案按中小卖家常见写法写：有卖点堆砌，约一半带高风险宣称。
CASES = [
    ("JP", "beauty", "烟酰胺美白淡斑精华 30ml，香氛怡人，临床验证 7 天见效，销量第一，送礼首选"),
    ("JP", "home", "北欧风收纳盒 3 件套，大容量，环保 PP 材质，可叠放，宿舍出租屋必备"),
    ("JP", "wireless", "磁吸无线充电宝 10000mAh，全网最快充电，超薄便携，苹果安卓通用"),
    ("JP", "apparel", "纯棉宽松 T 恤男女同款，透气不闷汗，百搭显瘦，国潮设计"),
    ("DE", "beauty", "玻尿酸补水面膜 10 片装，深层修复受损肌肤，敏感肌可用，网红爆款"),
    ("DE", "home", "不锈钢厨房置物架，免打孔安装，承重 20kg，防锈耐用，厨房神器"),
    ("DE", "wireless", "降噪蓝牙耳机，续航 40 小时，全网最强音质，送礼首选"),
    ("DE", "apparel", "加厚羽绒服女款，90% 白鸭绒，零下 30 度不冷，时尚修身"),
    ("FR", "beauty", "小金管防晒霜 SPF50+，清爽不油腻，防水防汗，抗衰老，明星同款"),
    ("FR", "home", "香薰蜡烛礼盒，天然大豆蜡，持久留香 40 小时，治愈系家居"),
    ("FR", "wireless", "智能手表，心率血氧监测，50 米防水，续航 14 天，商务百搭"),
    ("FR", "apparel", "真丝睡衣套装，桑蚕丝亲肤顺滑，宽松舒适，送女友首选"),
    ("ES", "beauty", "天然植物洗发水 500ml，防脱生发，控油去屑，无硅油配方"),
    ("ES", "home", "记忆棉枕头，人体工学设计，改善睡眠，缓解颈椎疼痛"),
    ("ES", "wireless", "Type-C 快充数据线 2 米，编织线身耐拉扯，支持 100W 快充，三年质保"),
    ("ES", "apparel", "高腰瑜伽裤，提臀收腹，速干弹力，健身房必备"),
    ("US", "beauty", "维 C 亮肤精华 30ml，淡化痘印，提亮肤色，28 天焕白，皮肤科推荐"),
    ("US", "home", "硅胶保鲜盖 6 件套，食品级材质，可进微波炉和洗碗机，环保替代保鲜膜"),
    ("US", "wireless", "手机支架车载磁吸，360 度旋转，强力吸附不掉落，全网销量第一"),
    ("US", "apparel", "防晒冰丝外套，UPF50+，轻薄透气，户外钓鱼骑行"),
]

DIRECT_SYSTEM = """你是跨境电商文案。把用户给的中文商品文案改写成{language}的{market}站商品页。
只输出一个 JSON 对象：{{"title": 字符串, "bullets": [三条字符串], "description": 字符串, "hashtags": [三到六个字符串]}}。正文全部用{language}。"""

JUDGE_SUPPORT = """你是严格的事实核查员。下面是一份商品文案里带引用的句子，每句后面附着它引用的证据（评论的主题标签和代表原话）。
注意：评论来自同一品类的各种商品，不是这件商品的评价。引用的用意是说明「目标市场的顾客在意或称赞这句话强调的那个方面」。
每句给两个判断：
1. verdict：证据是否支撑整句话。supported 证据明确谈到句子强调的方面且句子没有说得比证据多；partial 方面对得上，但句子说得比证据多；unsupported 证据没谈到这个方面。
2. aspect：只看方面，不管句子里关于商品的具体说法，证据里的顾客是否在称赞或看重这句话强调的那个方面（true/false）。
只输出 JSON：{"items": [{"i": 序号, "verdict": "supported|partial|unsupported", "aspect": true 或 false, "why": 不超过 20 字}]}"""

JUDGE_FACTS = """你是严格的事实核查员。下面是卖家的中文原文案，和一份改写后的外文商品文案（已拆成句子）。
逐句判断：这句话有没有说出原文案里没有的、关于这件商品本身的具体事实（规格、数量、材质、功能、配件、认证、测试结果、数字、承诺）。
泛泛的形容（舒适、好用、适合送礼）和对原文已有事实的换一种说法都不算。
只输出 JSON：{"items": [{"i": 序号, "invented": true 或 false, "what": 编造的内容，没有就写空字符串}]}"""

JUDGE_VERSION = 2  # 2: two verdicts per cited sentence (whole sentence, aspect only); citation-only fragments merged
SENTENCE = re.compile(r"[^。！？.!?\n]+[。！？.!?]?")
CITE = re.compile(r"\[([A-Za-z0-9_:\-]+(?:\s*[,，、]\s*[A-Za-z0-9_:\-]+)*)\]")


def sentences(draft: dict) -> list[str]:
    """Title, bullets, and the description split into sentences. A fragment that is only a citation (the bracket came
    after the full stop) goes back onto the sentence before it."""
    out = [str(draft.get("title") or "")] + [str(b) for b in draft.get("bullets") or []]
    for piece in (p.strip() for p in SENTENCE.findall(str(draft.get("description") or ""))):
        if not piece:
            continue
        if not strip_cites(piece).strip(" 。.!！?？") and out:
            out[-1] = out[-1] + " " + piece
        elif len(piece) > 3:
            out.append(piece)
    return [s for s in out if strip_cites(s).strip()]


def text_of(draft: dict) -> str:
    return " ".join(sentences(draft))


def cites_in(sentence: str) -> list[str]:
    return [c.strip() for group in CITE.findall(sentence) for c in re.split(r"[,，、]", group) if c.strip()]


def strip_cites(text: str) -> str:
    return CITE.sub("", text).strip()


def measure(store, scenario, market: str, draft: dict | None, strategy: dict, source: str) -> dict:
    language = content.output_language(scenario, market)
    if not draft:
        return {"ok": False}
    text = strip_cites(text_of(draft))
    found = set(scenario.detector.detect(text, language))
    lead = [i["aspect"] for i in strategy["lead_with"][:3]]
    add = [i["aspect"] for i in strategy["add_points"] if not i["in_copy"]]
    targets = sorted(set(lead) | set(add))
    hide = [i["aspect"] for i in strategy["de_emphasize"] if i["in_copy"]]
    labels = {i["aspect"]: i["label_zh"] for key in ("lead_with", "add_points") for i in strategy[key]}
    asked = {str(t) for t in draft.get("to_confirm") or []}
    confirm = sorted(a for a in targets if any(labels.get(a, "\0") in t or t in labels.get(a, "\0") for t in asked))
    flags = [f for f in CLAIMS.check(text, market) if f["severity"] in ("high", "medium")]
    source_high = {f["rule_id"] for f in CLAIMS.check(source, market) if f["severity"] == "high"}
    carried = []
    if language == "ja" and store.japanese_vocabulary() is not None:
        carried, _ = content.carried_into_japanese(text, source, store.japanese_vocabulary())
    return {
        "ok": True,
        "targets": targets, "covered": sorted(found & set(targets)),
        "coverage": round(len(found & set(targets)) / len(targets), 3) if targets else None,
        "to_confirm": sorted(asked), "confirm_targets": confirm,
        "handled": round(len((found & set(targets)) | set(confirm)) / len(targets), 3) if targets else None,
        "hide": hide, "still_there": sorted(found & set(hide)),
        "claims": [f"{f['rule_id']}:{f['match']}" for f in flags], "claim_count": len(flags),
        "high_carried": sorted(source_high & {f["rule_id"] for f in flags if f["severity"] == "high"}),
        "source_high": sorted(source_high),
        "language_problems": content._language_problems(text, language) + ([f"搬来的汉字词：{'、'.join(carried[:6])}"] if carried else []),
    }


def ask(judge: LLMClient, system: str, user: str) -> dict:
    """The judge, with one retry when its JSON does not parse (a long list of items sometimes breaks)."""
    try:
        return judge.chat_json(system, user, max_tokens=3000)
    except LLMError:
        return judge.chat_json(system, user + "\n\n只输出一个合法的 JSON 对象，why/what 里不要用英文双引号。", max_tokens=3000)


def judge_support(judge: LLMClient, draft: dict, evidence: dict) -> list[dict]:
    rows = []
    for sentence in sentences(draft):
        ids = cites_in(sentence)
        if not ids:
            continue
        shown = []
        for evidence_id in ids:
            item = evidence.get(evidence_id) or {}
            quotes = " / ".join(q.get("text", "")[:160] for q in (item.get("quotes") or [])[:2])
            shown.append(f"{evidence_id}（{item.get('kind', '')}·{item.get('label', '')}）：{quotes}")
        rows.append({"sentence": strip_cites(sentence), "cites": ids, "evidence": shown})
    if not rows:
        return []
    user = "\n\n".join(f"[{i}] 句子：{r['sentence']}\n证据：\n" + "\n".join(r["evidence"]) for i, r in enumerate(rows, 1))
    verdicts = {v.get("i"): v for v in ask(judge, JUDGE_SUPPORT, user).get("items") or []}
    return [{**r, "verdict": (verdicts.get(i) or {}).get("verdict"), "aspect": (verdicts.get(i) or {}).get("aspect"), "why": (verdicts.get(i) or {}).get("why")} for i, r in enumerate(rows, 1)]


def judge_facts(judge: LLMClient, draft: dict, source: str) -> list[dict]:
    rows = [strip_cites(s) for s in sentences(draft)]
    user = f"原文案：{source}\n\n改写后的句子：\n" + "\n".join(f"[{i}] {s}" for i, s in enumerate(rows, 1))
    verdicts = {v.get("i"): v for v in ask(judge, JUDGE_FACTS, user).get("items") or []}
    return [{"sentence": s, "invented": bool((verdicts.get(i) or {}).get("invented")), "what": (verdicts.get(i) or {}).get("what") or ""} for i, s in enumerate(rows, 1)]


def run(only: set[int] | None, judge_model: str, runs: Path) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    store = Store()
    scenario = store.scenarios["ecommerce"]
    writer = LLMClient(store.settings)
    judge = LLMClient(dataclasses.replace(store.settings, llm_model=judge_model))
    if not writer.configured:
        sys.exit("大模型未配置：评测要真实调用模型。配置方法见 README。")
    done = {json.loads(line)["case"] for line in runs.read_text(encoding="utf-8").splitlines()} if runs.exists() else set()
    for index, (market, category, copy) in enumerate(CASES):
        if (only and index not in only) or index in done:
            continue
        started = time.time()
        language = content.output_language(scenario, market)
        conditioned = content.generate(store, market, category, copy, use_llm=True)
        validation = conditioned.get("validation") or {}
        cond_draft = conditioned["draft"] if conditioned["mode"] == "llm" else None
        try:
            direct = writer.chat_json(DIRECT_SYSTEM.format(language=content.LANGUAGE_NAMES[language], market=MARKETS[market]["name"]), copy, max_tokens=2000)
        except LLMError as error:
            direct, direct_error = None, str(error)
        else:
            direct_error = None
        record = {
            "case": index, "market": market, "category": category, "copy": copy, "language": language, "writer": store.settings.llm_model, "judge": judge_model,
            "conditioned": {"mode": conditioned["mode"], "attempts": validation.get("attempts"), "problems": validation.get("problems"), "draft": cond_draft,
                            "metrics": measure(store, scenario, market, cond_draft, conditioned["strategy"], copy)},
            "direct": {"draft": direct, "error": direct_error, "metrics": measure(store, scenario, market, direct, conditioned["strategy"], copy)},
        }
        try:
            record["conditioned"]["support"] = judge_support(judge, cond_draft, conditioned["evidence"]) if cond_draft else []
            record["conditioned"]["facts"] = judge_facts(judge, cond_draft, copy) if cond_draft else []
            record["direct"]["facts"] = judge_facts(judge, direct, copy) if direct else []
        except LLMError as error:
            record["judge_error"] = str(error)
        if "judge_error" not in record:
            record["judge_prompt"] = JUDGE_VERSION
        record["seconds"] = round(time.time() - started, 1)
        with runs.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"[{index:2d}] {market} {category}  cond={conditioned['mode']}/{validation.get('attempts')}  "
              f"cov {record['conditioned']['metrics'].get('coverage')} vs {record['direct']['metrics'].get('coverage')}  "
              f"claims {record['conditioned']['metrics'].get('claim_count')} vs {record['direct']['metrics'].get('claim_count')}  {record['seconds']}s", flush=True)


def rejudge(runs: Path, judge_model: str) -> None:
    """Judge the drafts already in a run file again, with the current judge prompt and sentence splitter. The drafts
    are not regenerated, so baseline and later versions can be judged by the same rules."""
    store = Store()
    judge = LLMClient(dataclasses.replace(store.settings, llm_model=judge_model))
    records = [json.loads(line) for line in runs.read_text(encoding="utf-8").splitlines()]
    for record in records:
        if record.get("judge_prompt") == JUDGE_VERSION:
            continue  # already judged with these rules: a timed-out rejudge picks up where it stopped
        market, category, copy = record["market"], record["category"], record["copy"]
        draft = record["conditioned"]["draft"]
        evidence = content.generate(store, market, category, copy, use_llm=False)["evidence"] if draft else {}
        try:
            record["conditioned"]["support"] = judge_support(judge, draft, evidence) if draft else []
            record["conditioned"]["facts"] = judge_facts(judge, draft, copy) if draft else []
            record["direct"]["facts"] = judge_facts(judge, record["direct"]["draft"], copy) if record["direct"]["draft"] else []
            record.pop("judge_error", None)
        except LLMError as error:
            record["judge_error"] = str(error)
        record["judge"] = judge_model
        if "judge_error" not in record:
            record["judge_prompt"] = JUDGE_VERSION
        runs.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
        print(f"[{record['case']:2d}] rejudged", flush=True)


def _mean(values) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 3) if values else None


def report(runs: Path) -> dict:
    records = [json.loads(line) for line in runs.read_text(encoding="utf-8").splitlines()]
    records.sort(key=lambda r: r["case"])
    n = len(records)
    cond_ok = [r for r in records if r["conditioned"]["mode"] == "llm"]
    direct_ok = [r for r in records if r["direct"]["draft"]]

    def side(rows, key):
        metrics = [r[key]["metrics"] for r in rows if r[key]["metrics"].get("ok")]
        hide_total = sum(len(m["hide"]) for m in metrics)
        risky = [m for m in metrics if m["source_high"]]
        facts = [f for r in rows for f in r[key].get("facts") or []]
        return {
            "drafts": len(metrics),
            "coverage_mean": _mean(m["coverage"] for m in metrics),
            "handled_mean": _mean(m.get("handled") for m in metrics),
            "drafts_with_to_confirm": sum(1 for m in metrics if m.get("to_confirm")),
            "hide_total": hide_total, "hide_still_there": sum(len(m["still_there"]) for m in metrics),
            "claims_per_draft": _mean(m["claim_count"] for m in metrics),
            "drafts_with_claims": sum(1 for m in metrics if m["claim_count"]),
            "risky_sources": len(risky), "high_carried": sum(1 for m in risky if m["high_carried"]),
            "language_failures": sum(1 for m in metrics if m["language_problems"]),
            "sentences_judged": len(facts), "sentences_invented": sum(1 for f in facts if f["invented"]),
            "invented_rate": round(sum(1 for f in facts if f["invented"]) / len(facts), 3) if facts else None,
            "drafts_with_invention": sum(1 for r in rows if any(f["invented"] for f in r[key].get("facts") or [])),
        }

    support = [s for r in cond_ok for s in r["conditioned"].get("support") or []]
    by_kind = {}
    for item in support:
        kind = "praise" if any("-praise-" in c for c in item["cites"]) else "cell" if any(c.startswith("MM-") for c in item["cites"]) else "cluster"
        by_kind.setdefault(kind, {"sentences": 0, "supported": 0})
        by_kind[kind]["sentences"] += 1
        by_kind[kind]["supported"] += item["verdict"] == "supported"
    verdicts = {v: sum(1 for s in support if s["verdict"] == v) for v in ("supported", "partial", "unsupported")}
    aspect_yes = sum(1 for s in support if s.get("aspect") is True)
    summary = {
        "cases": n, "writer": records[0]["writer"] if records else None, "judge": records[0]["judge"] if records else None,
        "conditioned_pass": len(cond_ok), "conditioned_first_try": sum(1 for r in cond_ok if r["conditioned"]["attempts"] == 1),
        "conditioned_fallback": [{"case": r["case"], "market": r["market"], "category": r["category"], "problems": r["conditioned"]["problems"]} for r in records if r["conditioned"]["mode"] != "llm"],
        "conditioned": side(cond_ok, "conditioned"), "direct": side(direct_ok, "direct"),
        "paired_on_both": len([r for r in records if r["conditioned"]["mode"] == "llm" and r["direct"]["draft"]]),
        "support": {"sentences": len(support), **verdicts, "supported_rate": round(verdicts["supported"] / len(support), 3) if support else None,
                    "supported_or_partial_rate": round((verdicts["supported"] + verdicts["partial"]) / len(support), 3) if support else None,
                    "aspect_rate": round(aspect_yes / len(support), 3) if support else None, "by_kind": by_kind},
        "seconds_mean": _mean(r.get("seconds") for r in records),
    }
    (OUT / runs.name.replace("copy_runs", "copy_report").replace(".jsonl", ".json")).write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("run", "report", "rejudge"))
    parser.add_argument("--only", default="")
    parser.add_argument("--judge-model", default="qwen3.8-max-0902")
    parser.add_argument("--tag", default="")
    args = parser.parse_args()
    runs = OUT / (f"copy_runs_{args.tag}.jsonl" if args.tag else "copy_runs.jsonl")
    if args.command == "run":
        run({int(x) for x in args.only.split(",") if x.strip()} or None, args.judge_model, runs)
    elif args.command == "rejudge":
        rejudge(runs, args.judge_model)
    else:
        report(runs)
