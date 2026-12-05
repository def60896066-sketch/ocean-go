"""Read-only check for the simplified-only character list in app/content.py.

A character goes into that list only if it never turns up in traditional running text. This samples the
Cantonese corpora on disk (their traditional side) and prints every candidate that does occur, so it can be
dropped before the list is final.

Usage: python -I scripts/probe_simplified.py <project root> <utf-8 output file>
"""
import json
import sys
from collections import Counter
from pathlib import Path

root = Path(sys.argv[1])
raw = root / "data" / "raw"
CANDIDATES = (
    "这个说对时会发价国门问体业电话买卖东车质疗术卫师医药厅订网关让给还仅优喜欢乐团际货转灯饭饮馆尝鲜热预费线击择楼层岁归万与专丝严两丽义习乡书乱争于亏亚产亲亿从众传伟伤"
    "顾忆态护报担损换据数断显标树检残杀满认训议记讲许论设访证评识诉词试诗诚该详误钱针钉钓钟钢钥铁银锐锅锋错锡锦镜镇长闪闭闯闲间闷闹闸阁阅队阳阴阵阶陆陈险随隐难"
    "无几气汉动区华单双变过边开当忧怀总恶战执扫抢挂挥机杂权条样极构桥梦洁测烦烧爱环现画盖盘硕确码礼离种称稳紧纸练细终经结绝统绩续维编缘养写协压厂历号吗为么汤湾点"
    "务历励协南厂")
text = []
for path in sorted((raw / "HKAllen__cantonese-chinese-parallel-corpus").rglob("*.json"))[:1]:
    with path.open(encoding="utf-8") as handle:
        for index, line in enumerate(handle):
            if index >= 60000:
                break
            try:
                text.append(json.loads(line).get("yue") or "")
            except ValueError:
                continue
for path in sorted((raw / "raptorkwok__cantonese-chinese-parallel-corpus-base").rglob("train.json"))[:1]:
    with path.open(encoding="utf-8") as handle:
        for index, line in enumerate(handle):
            if index >= 60000:
                break
            try:
                text.append((json.loads(line).get("translation") or {}).get("yue") or "")
            except ValueError:
                pass
corpus = "".join(text)
counts = Counter(corpus)
seen = [ch for ch in dict.fromkeys(CANDIDATES) if counts.get(ch)]
lines = [f"traditional sample: {len(corpus):,} characters", f"candidates: {len(set(CANDIDATES))}"]
lines += [f"{ch} U+{ord(ch):04X} x{counts[ch]}" for ch in seen]
Path(sys.argv[2]).write_text("\n".join(lines), encoding="utf-8")
print(f"wrote {len(lines)} lines; {len(seen)} candidates occur in traditional text")
