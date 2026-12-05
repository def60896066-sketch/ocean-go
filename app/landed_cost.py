"""Landed cost: from a unit cost in renminbi to a margin range at a local price (2026-12-04, round 3).

Every rate comes from app/rules/landed_cost.yaml, which says what each number is: a reference range to judge the
order of magnitude and to compare markets, not a quote. Two cases are computed, so the answer is a range:

    optimistic   lowest tax, duty, commission and freight in the table
    pessimistic  highest of each

    price_gross  the price the buyer sees, in the market's currency, converted to renminbi
    tax          price_gross * t / (1 + t) where local prices include tax (the seller remits it), else 0
    commission   price_gross * c
    freight      per_kg * weight + per_piece
    duty         d * (unit_cost + freight)          (a CIF-like base)
    margin       price_gross - tax - commission - unit_cost - freight - duty

The break-even price and the price for the table's target margin are solved from the same formula.
Reading the unit cost and weight from a sentence ("成本 35 元，重 300g") is also here, so the planner can use it.
"""
from __future__ import annotations

import re
from functools import lru_cache

from app.config import MARKET_CURRENCY, MARKETS, RULES_DIR
from app.rule_engine import load_yaml

GROUP_NAMES = {"cosmetics": "化妆品", "electronics": "电器与无线", "toys": "玩具与儿童用品", "food": "食品", "textiles": "纺织服装"}

COST = re.compile(r"(?:单件成本|成本价|成本|进价|采购价|出厂价|拿货价|进货价)\s*(?:是|为|约|大概|大约|在|改成|改为|变成|降到|涨到)?\s*[:：]?\s*(?:¥|￥|RMB|rmb)?\s*(\d+(?:\.\d+)?)\s*(?:元|块|rmb|RMB|人民币)?")
WEIGHT = re.compile(r"(?:重量?|毛重|净重|单件重)\s*(?:是|为|约|大概|大约)?\s*[:：]?\s*(\d+(?:\.\d+)?)\s*(kg|KG|公斤|千克|g|G|克)")
WEIGHT_AFTER = re.compile(r"(\d+(?:\.\d+)?)\s*(kg|KG|公斤|千克)(?:重)?")
PRICE = re.compile(r"(?:售价|卖价|定价|零售价|标价|卖到|卖)\s*(?:是|为|约|定在|打算|想)?\s*[:：]?\s*(\d[\d,]*(?:\.\d+)?)\s*(万)?\s*(日元|円|美元|欧元|英镑|韩元|원|雷亚尔|比索|泰铢|令吉|澳元|加元|兹罗提|里拉|卢布|港币|港元|越南盾|印尼盾|迪拉姆|里亚尔)")
UNIT_CURRENCY = {"日元": "JPY", "円": "JPY", "美元": "USD", "欧元": "EUR", "英镑": "GBP", "韩元": "KRW", "원": "KRW", "雷亚尔": "BRL", "比索": "MXN",
                 "泰铢": "THB", "令吉": "MYR", "澳元": "AUD", "加元": "CAD", "兹罗提": "PLN", "里拉": "TRY", "卢布": "RUB", "港币": "HKD", "港元": "HKD",
                 "越南盾": "VND", "印尼盾": "IDR", "迪拉姆": "AED", "里亚尔": "SAR"}


@lru_cache(maxsize=1)
def load_table() -> dict:
    return load_yaml(RULES_DIR / "landed_cost.yaml")


def read_numbers(*texts: str | None) -> dict:
    """unit_cost (renminbi), weight_kg and a stated price {value, currency} read from the task text and the facts."""
    text = " ".join(t for t in texts if t)
    found: dict = {}
    cost = COST.search(text)
    if cost:
        found["unit_cost"] = float(cost.group(1))
    weight = WEIGHT.search(text) or WEIGHT_AFTER.search(text)
    if weight:
        value, unit = float(weight.group(1)), weight.group(2).lower()
        found["weight_kg"] = value / 1000 if unit in ("g", "克") else value
    price = PRICE.search(text)
    if price:
        value = float(price.group(1).replace(",", "")) * (10000 if price.group(2) else 1)
        found["sell_price"] = {"value": value, "currency": UNIT_CURRENCY[price.group(3)]}
    return found


def market_rates(market: str, groups: list[str] | None = None) -> dict | None:
    """The table's rates for one market, with the duty range of the first product group that overrides it."""
    table = load_table()
    entry = table["markets"].get(market)
    if not entry:
        return None
    duty_table = entry.get("duty") or {}
    group = next((g for g in groups or [] if g in duty_table), None)
    currency = MARKET_CURRENCY.get(market)
    return {"market": market, "market_name": MARKETS.get(market, {}).get("name", market), "currency": currency,
            "fx": (table.get("fx_to_cny") or {}).get(currency), "tax": entry["tax"], "price_includes_tax": entry.get("price_includes_tax", True),
            "duty": duty_table.get(group) or duty_table.get("default") or [0.0, 0.0], "duty_group": GROUP_NAMES.get(group) if group else None,
            "platform": entry.get("platform") or {}, "ship_per_kg": entry["ship_per_kg"], "ship_per_piece": entry["ship_per_piece"],
            "note": entry.get("note"), "as_of": table.get("as_of")}


def _case(rates: dict, unit_cost: float, weight: float, price_cny: float | None, pick: int) -> dict:
    tax_rate = rates["tax"][pick] if rates["price_includes_tax"] else 0.0
    commission_rate = rates["platform"].get("commission", [0, 0])[pick]
    duty_rate = rates["duty"][pick]
    freight = rates["ship_per_kg"][pick] * weight + rates["ship_per_piece"][pick]
    duty = duty_rate * (unit_cost + freight)
    fixed = unit_cost + freight + duty
    variable = commission_rate + tax_rate / (1 + tax_rate)  # share of the gross price that never reaches the seller
    target = load_table().get("target_margin", 0.3)
    row = {"tax_rate": tax_rate, "commission_rate": commission_rate, "duty_rate": duty_rate, "freight": freight, "duty": duty,
           "break_even_cny": fixed / (1 - variable) if variable < 1 else None,
           "target_price_cny": fixed / (1 - variable - target) if variable + target < 1 else None}
    if price_cny is not None:
        tax = price_cny * tax_rate / (1 + tax_rate)
        commission = price_cny * commission_rate
        margin = price_cny - tax - commission - fixed
        row.update(tax=tax, commission=commission, margin=margin, margin_rate=margin / price_cny if price_cny else None)
    return row


def estimate(market: str, unit_cost: float | None, weight_kg: float | None, price_local: float | None, groups: list[str] | None = None) -> dict | None:
    """Both cases for one market. Without a unit cost only the rates and the share of the price that goes to tax and
    commission are returned; without a price, the break-even and target prices but no margin."""
    rates = market_rates(market, groups)
    if rates is None:
        return None
    table = load_table()
    weight = weight_kg if weight_kg and weight_kg > 0 else table.get("default_weight_kg", 0.5)
    fx = rates["fx"]
    price_cny = price_local * fx if price_local and fx else None
    result = {**rates, "unit_cost": unit_cost, "weight_kg": weight, "weight_assumed": not (weight_kg and weight_kg > 0),
              "price_local": price_local, "price_cny": price_cny, "target_margin": table.get("target_margin", 0.3)}
    if unit_cost is None:
        return result
    best, worst = _case(rates, unit_cost, weight, price_cny, 0), _case(rates, unit_cost, weight, price_cny, 1)
    result.update(optimistic=best, pessimistic=worst)
    for key in ("break_even", "target_price"):
        values = [case[f"{key}_cny"] for case in (best, worst) if case[f"{key}_cny"] is not None]
        result[f"{key}_local"] = [v / fx for v in values] if fx and values else None
    if price_cny is not None:
        result["margin_range"] = [worst["margin"], best["margin"]]
        result["margin_rate_range"] = [worst["margin_rate"], best["margin_rate"]]
    return result


def assumptions_text(rates: dict) -> str:
    """One line of the rates used, for the evidence ledger: what a reader needs to check the arithmetic."""
    def pct(pair):
        low, high = (round(v * 100, 1) for v in pair)
        return f"{low:g}%" if low == high else f"{low:g}%–{high:g}%"
    tax = pct(rates["tax"]) + ("（标价含税）" if rates["price_includes_tax"] else "（标价不含税，买家另付）")
    return (f"税 {tax}；关税 {pct(rates['duty'])}" + (f"（{rates['duty_group']}）" if rates.get("duty_group") else "")
            + f"；{rates['platform'].get('name', '平台')}佣金 {pct(rates['platform'].get('commission', [0, 0]))}"
            + f"；小包运费 {rates['ship_per_kg'][0]}–{rates['ship_per_kg'][1]} 元/kg + {rates['ship_per_piece'][0]}–{rates['ship_per_piece'][1]} 元/件"
            + (f"；参考汇率 1 {rates['currency']} ≈ {rates['fx']} 元" if rates.get("fx") else "")
            + f"（{rates.get('as_of')} 参考区间）。{rates.get('note') or ''}")


__all__ = ["GROUP_NAMES", "assumptions_text", "estimate", "load_table", "market_rates", "read_numbers"]
