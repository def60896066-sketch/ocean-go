"""Mine what the three kinds of user actually say on Zhihu, to check the product's pain-point hypotheses.

Usage:
  python scripts/pain_mine.py                     fetch, then analyse
  python scripts/pain_mine.py fetch               search Zhihu in each persona's own words; save build/research/pains/
  python scripts/pain_mine.py analyse             keyword counts (jieba) and one model call per persona
  python scripts/pain_mine.py fetch --scenario gba_life [--scenario …]

Until 2026-12-02 every pain point in the docs was a hypothesis ("待验证的痛点假设"). This script is the check:
what sellers, export salespeople and GBA merchants ask and complain about on Zhihu, in their own words.

fetch     about 45 searches through the paced ZhihuClient (the day's quota for 知乎搜索 is 5000); results are
          cached for six hours, so a second run costs nothing.
analyse   for each probe (a named hypothesis, written as keywords) it counts the snippets that mention it and
          their votes; it lists what jieba finds most characteristic; then it asks the configured model to
          condense the corpus into pains, and keeps a pain only where every link it gives was in the corpus.
          One model call per persona, cached. Print it to a UTF-8 file and read that.
Never prints the secret.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import BUILD_DIR, Settings  # noqa: E402
from app.llm import LLMClient  # noqa: E402
from app.zhihu import ZhihuClient, ZhihuError  # noqa: E402
from app.zhihu_voice import clean  # noqa: E402

OUT_DIR = BUILD_DIR / "research" / "pains"

# Each persona in its own words. Queries are written the way the person would type them into Zhihu.
QUERIES = {
    "ecommerce": [
        "亚马逊 listing 文案 怎么写", "跨境电商 文案 不会外语 怎么办", "日本亚马逊 美妆 卖家 经验", "做跨境电商 最难的是什么",
        "亚马逊 新手 listing 被拒 违规", "跨境 小卖家 运营 一个人 忙不过来", "AI 写 listing 靠谱吗", "德国亚马逊 退货 认证 经验",
        "tiktok 越南 带货 文案 经验", "跨境电商 新手 选品 运营 踩坑", "亚马逊 差评 怎么办 listing 改", "国货 美妆 出海 日本 怎么做",
        "跨境电商 翻译 机翻 listing 效果", "亚马逊 五点描述 标题 怎么写", "跨境 卖家 日语 学习 要不要",
    ],
    "foreign_trade": [
        "外贸 询盘 回复 技巧", "外贸 询盘 没下文 怎么跟进", "外贸 开发信 回复率 低", "外贸 新手 最难 什么", "外贸客户 压价 怎么办",
        "德国客户 特点 谈判", "小家电 出口 认证 欧洲", "外贸 回复 邮件 英语 不好", "外贸 AI 写邮件 靠谱吗", "外贸 样品 跟进 客户 不回复",
        "外贸 报价单 要写什么", "美国客户 采购 习惯 供应商", "日本客户 询盘 特点", "外贸 询盘 分级 真假",
    ],
    "gba_life": [
        "深圳 商家 怎么吸引 港客", "港人北上 消费 习惯", "港客 生意 怎么做 经验", "港人 北上 牙科 推介 注意", "小红书 港客 引流 深圳 店",
        "港人 北上 消费 支付 微信 支付宝", "深圳 餐厅 港客 排队 口岸", "珠海 商场 澳门顾客 生意", "港人 北上 美容 按摩 中伏",
        "做香港人生意 文案 繁体 粤语", "港人 北上 消费 投诉 收费", "深圳 美发 美甲 港客 推荐", "香港人 深圳 看病 医疗券 牙科",
        "内地商家 港客 服务 普通话 粤语", "澳门人 珠海 消费 习惯",
    ],
}

# The hypotheses the docs state, as keywords. A count says how much the corpus talks about it; it is not proof.
PROBES = {
    "ecommerce": {
        "不懂外语、机翻生硬": r"日语|德语|外语|小语种|翻译|机翻|英文不好|语言不通|英语不好",
        "不知道顾客在意什么": r"在意|需求|偏好|喜好|痛点|买家心理|消费者心理",
        "平台规则、违规、下架": r"违规|下架|封店|封号|被拒|审核不|合规|侵权",
        "选品": r"选品",
        "流量、广告": r"广告|流量|曝光|ACOS|竞价|推广费",
        "差评、退货": r"差评|退货|退款",
        "一个人忙不过来": r"一个人|独自|忙不过|人手|精力有限|时间不够",
        "用 AI": r"\bAI\b|ChatGPT|GPT|大模型|人工智能",
        "物流、认证、清关": r"物流|认证|清关|FBA|头程|海外仓",
        "文化差异": r"文化差异|禁忌|习俗|宗教",
    },
    "foreign_trade": {
        "询盘没下文、要跟进": r"没下文|不回复|已读不回|跟进|没回|石沉大海|没回音",
        "开发信回复率低": r"开发信|回复率|冷邮件|cold email",
        "只会报价、做问答题": r"只会报价|问答题|直接报价|盲报价",
        "要问回去、需求不清": r"问清|补问|需求不明确|需求不清|分级|背景调查|客户调查|了解客户",
        "英语不好": r"英语|英文|口语|外语水平|邮件写作|英文不好",
        "客户压价": r"压价|砍价|讨价还价|嫌贵|价格高",
        "认证、单证": r"认证|证书|单证|清关|报关",
        "不同国家客户不一样": r"德国|美国|日本|欧洲|文化差异|国家不同|各国",
        "用 AI": r"\bAI\b|ChatGPT|GPT|大模型|人工智能",
        "套话、通用、AI 味": r"通用|模板|套话|废话|AI味|AI 味|个性化|千篇一律",
        "样品": r"样品|打样|寄样",
        "付款、骗子、风险": r"付款|信用证|骗子|骗局|风险|诈骗",
    },
    "gba_life": {
        "怎么吸引港客、引流": r"吸引|引流|获客|推广|营销|小红书|抖音|Instagram|宣传",
        "港人在意什么": r"在意|习惯|讲究|偏好|喜欢|看重|在乎",
        "价格、汇率、港币": r"港币|汇率|港元|性价比|便宜|价格|人均|划算",
        "交通、口岸": r"口岸|过关|通关|交通|地铁|高铁|福田|罗湖|拱北|深圳湾",
        "支付": r"支付|微信|支付宝|八达通|Visa|Mastercard|收款",
        "收费透明、隐形收费": r"加一|服务费|隐形|乱收|收费|茶位|加收|透明",
        "语言、粤语、繁体": r"粤语|普通话|语言|繁体|英文|双语",
        "预约、排队": r"预约|排队|等位|取号",
        "证件、手机号、医保": r"回乡证|居住证|身份证|医保|保险|医疗券|手机号",
        "服务态度、赶客": r"态度|赶客|服务好|服务差",
        "投诉、中伏": r"中伏|投诉|踩雷|避雷|黑店",
    },
}

READERS = {"ecommerce": "中小跨境卖家（在亚马逊、TikTok 等平台卖货的中国卖家）", "foreign_trade": "湾区外贸业务员（给海外采购商回询盘、写开发信）",
           "gba_life": "深圳、珠海等湾区城市面向港澳顾客的商家（餐饮、牙科、美容、商场等）"}

SYSTEM = """你是用户研究员。任务：只根据给出的知乎内容，归纳这类人在「写文案、做内容、跟对面的人沟通」上的真实痛点。
规则：
1. 每条痛点一句话，写成这类人自己会说的话；strength 按讨论的热度（赞同数、出现次数）分 strong / medium / weak。
2. 每条痛点必须给出 evidence（知乎链接，只能用列表里出现过的）和 quote（列表里最有代表性的一句原话，照抄）。
3. 不要用你自己的常识补充列表里没有的痛点；列表里几乎没人提的事，写进 not_pains。
4. product_implication 写这对「出海洞察与文案改写工具」意味着什么，一条一句。
5. surprises 写和"想当然"不一样的地方。
6. 只输出一个 JSON 对象：{"pains": [{"pain": "", "strength": "", "evidence": ["", ""], "quote": "", "n_mentions": 0, "product_implication": ""}], "not_pains": [""], "surprises": [""]}。"""


def fetch(scenarios: list[str]) -> None:
    client = ZhihuClient(Settings.from_env())
    if not client.configured:
        print("zhihu not configured")
        return
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for scenario in scenarios:
        rows: dict[str, dict] = {}
        for query in QUERIES[scenario]:
            try:
                result = client.search_zhihu(query)
            except ZhihuError as error:
                print(f"  ERROR {scenario} {query}: {error.code} {error.message[:80]}")
                continue
            items = (result.get("data") or {}).get("Items") or []
            for item in items:
                key = str(item.get("ContentID") or item.get("Url"))
                if not key or key in rows or not clean(item.get("ContentText")):
                    continue
                rows[key] = {"content_id": key, "queries": [query], "title": clean(item.get("Title")), "url": (item.get("Url") or "").split("?")[0],
                             "votes": item.get("VoteUpCount") or 0, "authority": item.get("AuthorityLevel"), "author": item.get("AuthorName"),
                             "kind": item.get("ContentType"), "text": clean(item.get("ContentText")), "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            print(f"  {scenario:<13} {len(items):>2} 条  {query}", flush=True)
        path = OUT_DIR / f"{scenario}.jsonl"
        # one row per line; U+2028 and its kind inside a snippet are escaped, or a line-based reader would split the row
        path.write_text("".join(json.dumps(row, ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029").replace("\x85", "\\u0085") + "\n" for row in rows.values()), encoding="utf-8")
        print(f"{scenario}: {len(rows)} unique snippets -> {path}")


def load(scenario: str) -> list[dict]:
    path = OUT_DIR / f"{scenario}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()] if path.exists() else []


def analyse(scenarios: list[str], out) -> None:
    import jieba.analyse  # noqa: F401 - imported here so that fetch does not pay for it

    llm = LLMClient(Settings.from_env())
    for scenario in scenarios:
        rows = load(scenario)
        if not rows:
            print(f"\n######## {scenario}: nothing fetched", file=out)
            continue
        total_votes = sum(int(row["votes"] or 0) for row in rows)
        print(f"\n######## {scenario}  {len(rows)} 条不重复内容，赞同合计 {total_votes}，来自 {len(QUERIES[scenario])} 个查询词", file=out)
        print("\n== 假设探针（命中条数 / 命中内容的赞同合计） ==", file=out)
        for name, pattern in PROBES[scenario].items():
            regex = re.compile(pattern, re.IGNORECASE)
            hits = [row for row in rows if regex.search(row["title"] + "。" + row["text"])]
            print(f"  {name:<14} {len(hits):>3} / {len(rows)}   赞同 {sum(int(r['votes'] or 0) for r in hits):>6}", file=out)
        print("\n== jieba 关键词（TF-IDF） ==", file=out)
        for text, label in ((("\n".join(row["title"] for row in rows)), "标题"), ("\n".join(row["text"][:400] for row in rows), "正文前 400 字")):
            print(f"  {label}: " + "、".join(f"{word}({weight:.0f})" for word, weight in jieba.analyse.extract_tags(text, topK=45, withWeight=True)), file=out)
        print("\n== 每个查询词里赞同最高的几条 ==", file=out)
        by_query: dict[str, list[dict]] = {}
        for row in rows:
            for query in row["queries"]:
                by_query.setdefault(query, []).append(row)
        for query, items in by_query.items():
            top = sorted(items, key=lambda row: -(int(row["votes"] or 0)))[:6]
            print(f"  [{query}] {len(items)} 条", file=out)
            for row in top:
                print(f"     赞 {str(row['votes']):>6}  {row['title'][:60]}", file=out)
        ranked = sorted(rows, key=lambda row: -int(row["votes"] or 0))
        print("\n== 整体赞同最高的 12 条 ==", file=out)
        for row in ranked[:12]:
            print(f"     赞 {str(row['votes']):>6}  {row['title'][:64]}  {row['url']}", file=out)

        if not llm.configured:
            print("\n== 模型未配置，跳过归纳 ==", file=out)
            continue
        picked = ranked[:150]
        listing = "\n".join(f"[{i}] (赞同 {row['votes']}) {row['title'][:70]} | {row['url']} | {row['text'][:150]}" for i, row in enumerate(picked, 1))
        user = f"这类人：{READERS[scenario]}\n搜索词：{'；'.join(QUERIES[scenario])}\n\n【知乎内容】共 {len(picked)} 条\n{listing}"
        try:
            summary = llm.chat_json(SYSTEM, user, max_tokens=4000)
        except Exception as error:  # noqa: BLE001 - the report is written even when the model fails
            print(f"\n== 模型归纳失败：{type(error).__name__}: {str(error)[:160]} ==", file=out)
            continue
        known = {row["url"] for row in rows}
        quotes = {row["text"] for row in rows} | {row["title"] for row in rows}
        pains = []
        for pain in summary.get("pains") or []:
            links = [url for url in pain.get("evidence") or [] if url in known]
            if not links:
                continue  # a pain whose links are not in the corpus is the model's own idea
            quote = str(pain.get("quote") or "")
            verified = any(quote[:30] in text for text in quotes) if len(quote) >= 8 else False
            pains.append({**pain, "evidence": links, "quote_verified": verified})
        print("\n== 模型归纳（只保留链接能在语料里找到的痛点） ==", file=out)
        for pain in sorted(pains, key=lambda p: {"strong": 0, "medium": 1}.get(p.get("strength"), 2)):
            mark = "原话已核对" if pain["quote_verified"] else "原话未逐字核到"
            print(f"  [{pain.get('strength', '?'):<6}|{mark}] {pain.get('pain')}\n         原话：{str(pain.get('quote'))[:150]}\n         链接：{'  '.join(pain['evidence'][:2])}\n         对产品：{pain.get('product_implication')}", file=out)
        print(f"  -- 几乎没人提：{'；'.join(summary.get('not_pains') or [])}", file=out)
        print(f"  -- 意外：{'；'.join(summary.get('surprises') or [])}", file=out)
        (OUT_DIR / f"{scenario}.summary.json").write_text(json.dumps({"pains": pains, "not_pains": summary.get("not_pains"), "surprises": summary.get("surprises")}, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", nargs="?", default="all", choices=["all", "fetch", "analyse"])
    parser.add_argument("--scenario", action="append", choices=list(QUERIES))
    parser.add_argument("--out", default=str(BUILD_DIR / "research" / "pains_report.txt"))
    args = parser.parse_args()
    scenarios = args.scenario or list(QUERIES)
    if args.mode in ("all", "fetch"):
        fetch(scenarios)
    if args.mode in ("all", "analyse"):
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as out:
            analyse(scenarios, out)
        print(f"report -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
