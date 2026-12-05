"""Paths and settings for the MVP. Secrets come only from the environment or the project .env."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

APP_DIR = Path(__file__).resolve().parent
ROOT_DIR = APP_DIR.parent
load_dotenv(ROOT_DIR / ".env")  # never overrides a variable that is already set

DATA_RAW_DIR = ROOT_DIR / "data" / "raw"
BUILD_DIR = ROOT_DIR / "build"
RULES_DIR = APP_DIR / "rules"
STATIC_DIR = APP_DIR / "static"

DATASETS = {
    "marc": DATA_RAW_DIR / "srvmishra832__multilingual-amazon-reviews-6-languages",
    "tiktok": DATA_RAW_DIR / "Octoparse__tiktok-brand-monitoring-beauty-sample",
    "shofo": DATA_RAW_DIR / "Shofo__shofo-tiktok-general-small__metadata",
    "zhvie": DATA_RAW_DIR / "ntquang0410__zh-vie_ecom",
    "culturelens": DATA_RAW_DIR / "sameearif__CultureLens",
}
# The old L'Oréal project's Amazon Beauty file is optional; point LOREAL_RAW_DIR elsewhere to use another copy.
LOREAL_RAW_DIR = Path(os.environ.get("LOREAL_RAW_DIR", r"D:\02_Studies\比赛\欧莱雅黑客松-美妆数分赛道\data\raw"))

VOICE_PATH = BUILD_DIR / "voice.parquet"
CATALOG_PATH = BUILD_DIR / "catalog.json"
MODELS_DIR = BUILD_DIR / "models"
INSIGHTS_DIR = BUILD_DIR / "insights"
CACHE_DIR = BUILD_DIR / "cache"

MARKETS = {
    "JP": {"name": "日本", "language": "ja", "iso3": "JPN"},
    "DE": {"name": "德国", "language": "de", "iso3": "DEU"},
    "FR": {"name": "法国", "language": "fr", "iso3": "FRA"},
    "ES": {"name": "西班牙", "language": "es", "iso3": "ESP"},
    "US": {"name": "美国", "language": "en", "iso3": "USA"},
    "CN": {"name": "中国（对照）", "language": "zh", "iso3": "CHN"},
    "VN": {"name": "越南", "language": "vi", "iso3": "VNM"},
    "GLOBAL": {"name": "海外社媒样本", "language": "multi", "iso3": None},
    # 港澳只在"迎客"场景里当收信方市场：本地没有评论数据，收信方一侧靠全网搜索。语言记作粤语（yue），词典按繁体和粤语用词写。
    "HK": {"name": "香港", "language": "yue", "iso3": "HKG"},
    "MO": {"name": "澳门", "language": "yue", "iso3": "MAC"},
}
# 开放市场（2026-12-04）：没有评论库、也没有当地语言词典的市场。认得出来，但证据只能现查：
# 开放调研（全网搜索，中文行业页 + 英文页 + 当地语言页分开标注）、价格扫描、合规清单、知乎过来人。
# en 用在英文查询词里，currency 给价格扫描认币种，review 是当地语言的“评价”一词，words 用来从一句话里认出市场。
OPEN_MARKETS = {
    "KR": {"name": "韩国", "language": "ko", "iso3": "KOR", "en": "South Korea", "currency": "KRW", "review": "후기",
           "words": ["韩国", "韩站", "酷澎", "coupang", "south korea", "korea", "韩语"]},
    "TH": {"name": "泰国", "language": "th", "iso3": "THA", "en": "Thailand", "currency": "THB", "review": "รีวิว",
           "words": ["泰国", "thailand", "泰语"]},
    "ID": {"name": "印尼", "language": "id", "iso3": "IDN", "en": "Indonesia", "currency": "IDR", "review": "ulasan",
           "words": ["印尼", "印度尼西亚", "indonesia", "tokopedia"]},
    "MY": {"name": "马来西亚", "language": "ms", "iso3": "MYS", "en": "Malaysia", "currency": "MYR", "review": "ulasan",
           "words": ["马来西亚", "大马", "malaysia"]},
    "PH": {"name": "菲律宾", "language": "en", "iso3": "PHL", "en": "the Philippines", "currency": "PHP", "review": "review",
           "words": ["菲律宾", "philippines"]},
    "BR": {"name": "巴西", "language": "pt", "iso3": "BRA", "en": "Brazil", "currency": "BRL", "review": "avaliação",
           "words": ["巴西", "brazil", "brasil", "葡语"]},
    "MX": {"name": "墨西哥", "language": "es", "iso3": "MEX", "en": "Mexico", "currency": "MXN", "review": "opiniones",
           "words": ["墨西哥", "mexico", "méxico"]},
    "GB": {"name": "英国", "language": "en", "iso3": "GBR", "en": "the UK", "currency": "GBP", "review": "review",
           "words": ["英国", "英站", "united kingdom", "britain"]},
    "IT": {"name": "意大利", "language": "it", "iso3": "ITA", "en": "Italy", "currency": "EUR", "review": "recensioni",
           "words": ["意大利", "意站", "italy", "意大利语"]},
    "SA": {"name": "沙特", "language": "ar", "iso3": "SAU", "en": "Saudi Arabia", "currency": "SAR", "review": "تقييم",
           "words": ["沙特", "saudi"]},
    "AE": {"name": "阿联酋", "language": "ar", "iso3": "ARE", "en": "the UAE", "currency": "AED", "review": "تقييم",
           "words": ["阿联酋", "迪拜", "dubai", "uae"]},
    "AU": {"name": "澳大利亚", "language": "en", "iso3": "AUS", "en": "Australia", "currency": "AUD", "review": "review",
           "words": ["澳大利亚", "澳洲", "australia"]},
    "CA": {"name": "加拿大", "language": "en", "iso3": "CAN", "en": "Canada", "currency": "CAD", "review": "review",
           "words": ["加拿大", "canada"]},
    "PL": {"name": "波兰", "language": "pl", "iso3": "POL", "en": "Poland", "currency": "PLN", "review": "opinie",
           "words": ["波兰", "poland", "allegro"]},
    "TR": {"name": "土耳其", "language": "tr", "iso3": "TUR", "en": "Turkey", "currency": "TRY", "review": "yorum",
           "words": ["土耳其", "turkey", "türkiye", "trendyol"]},
    "RU": {"name": "俄罗斯", "language": "ru", "iso3": "RUS", "en": "Russia", "currency": "RUB", "review": "отзывы",
           "words": ["俄罗斯", "russia", "wildberries"]},
    "NL": {"name": "荷兰", "language": "nl", "iso3": "NLD", "en": "the Netherlands", "currency": "EUR", "review": "ervaringen",
           "words": ["荷兰", "netherlands"]},
}
for _code, _entry in OPEN_MARKETS.items():
    MARKETS.setdefault(_code, {"name": _entry["name"], "language": _entry["language"], "iso3": _entry["iso3"], "open": True})
# 已有市场的英文名和币种：价格扫描和开放调研对它们同样可用。
MARKET_EN = {"JP": "Japan", "DE": "Germany", "FR": "France", "ES": "Spain", "US": "the US", "VN": "Vietnam", "HK": "Hong Kong", "MO": "Macau",
             **{code: entry["en"] for code, entry in OPEN_MARKETS.items()}}
MARKET_CURRENCY = {"JP": "JPY", "DE": "EUR", "FR": "EUR", "ES": "EUR", "US": "USD", "VN": "VND", "HK": "HKD", "MO": "MOP", "CN": "CNY",
                   **{code: entry["currency"] for code, entry in OPEN_MARKETS.items()}}
LANGUAGE_TO_MARKET = {"ja": "JP", "de": "DE", "fr": "FR", "es": "ES", "en": "US", "zh": "CN", "vi": "VN"}

CATEGORY_NAMES = {
    "beauty": "美妆", "home": "家居", "wireless": "无线与数码配件", "book": "图书", "sports": "运动户外",
    "apparel": "服饰", "toy": "玩具", "pc": "电脑", "home_improvement": "家装", "kitchen": "厨具",
    "drugstore": "药妆日用", "electronics": "电器", "shoes": "鞋靴", "baby": "母婴", "food": "食品",
    "auto": "汽车用品", "bags": "箱包", "fashion": "时尚", "all": "全部品类", "other": "其他品类",
}


BAILIAN_PUBLIC_ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1"  # 阿里云百炼，北京，未指定业务空间时的地址
BAILIAN = ("bailian", "dashscope", "bailian-cn", "百炼")
TRUTHY = ("1", "true", "yes", "on")
# Zhihu's open API limits how fast one API may be called (measured 2026-12-02, see app/zhihu.py): the service
# keeps this many seconds between two calls to the same API, and after a 30001 waits this long and tries once more.
ZHIHU_MIN_INTERVAL_S = 2.5
ZHIHU_RETRY_WAIT_S = 20


def _int_or_none(value: str | None) -> int | None:
    return int(value) if value and str(value).strip().isdigit() else None


def _float(value: str | None, default: float) -> float:
    try:
        return float(value) if value is not None and str(value).strip() else default
    except ValueError:
        return default  # a malformed number falls back to the measured default rather than failing start-up


def _json_object(value: str | None) -> dict:
    if not value or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except ValueError:
        return {}  # a malformed LLM_EXTRA_BODY is ignored rather than failing start-up; /api/health shows what was sent
    return parsed if isinstance(parsed, dict) else {}


@dataclass(frozen=True)
class Settings:
    """Everything the service needs at runtime. Construct with from_env() in production."""

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_s: int = 60
    llm_extra_body: dict = field(default_factory=dict)  # provider-specific parameters sent with every request
    llm_max_tokens: int | None = None  # an upper bound on any call's max_tokens; None leaves each call's own bound
    llm_provider: str = ""  # a label only, shown by /api/health
    zhihu_access_secret: str = ""
    zhihu_api_base: str = "https://developer.zhihu.com"
    zhihu_timeout_s: int = 30
    # Pacing is off when Settings is built directly (tests, with a fake transport); from_env() turns it on.
    zhihu_min_interval_s: float = 0.0
    zhihu_retry_wait_s: float = 0.0
    zhihu_oauth_app_id: str = ""
    zhihu_oauth_app_key: str = field(default="", repr=False)
    zhihu_oauth_redirect_uri: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        base_url, key, model = env.get("LLM_BASE_URL", "").rstrip("/"), env.get("LLM_API_KEY", ""), env.get("LLM_MODEL", "")
        timeout, max_tokens, extra = env.get("LLM_TIMEOUT_S", ""), _int_or_none(env.get("LLM_MAX_TOKENS")), _json_object(env.get("LLM_EXTRA_BODY"))
        provider = env.get("LLM_PROVIDER", "").strip().lower()
        # A provider family fills in whatever the generic names leave empty, so that one .env serves this project
        # and the ones written with the provider's own variable names. 阿里云百炼 is the family in use.
        bailian_key = env.get("DASHSCOPE_API_KEY", "") or env.get("BAILIAN_API_KEY", "")
        if not (base_url and key and model) and (env.get("BAILIAN_BASE_URL") or bailian_key or env.get("BAILIAN_MODEL") or provider in BAILIAN):
            base_url = base_url or env.get("BAILIAN_BASE_URL", "").rstrip("/") or BAILIAN_PUBLIC_ENDPOINT
            key = key or bailian_key
            model = model or env.get("BAILIAN_MODEL", "") or env.get("DASHSCOPE_MODEL", "")
            timeout = timeout or env.get("BAILIAN_TIMEOUT_SECONDS", "") or env.get("DASHSCOPE_TIMEOUT_S", "")
            max_tokens = max_tokens or _int_or_none(env.get("BAILIAN_MAX_TOKENS"))
            thinking = env.get("BAILIAN_ENABLE_THINKING", "").strip().lower()
            if thinking:  # sent only when set explicitly: a model without a thinking mode may reject the parameter
                extra = {**extra, "enable_thinking": thinking in TRUTHY}
            provider = provider or "bailian"
        return cls(
            llm_base_url=base_url,
            llm_api_key=key,
            llm_model=model,
            llm_timeout_s=int(timeout) if str(timeout).strip().isdigit() else 60,
            llm_extra_body=extra,
            llm_max_tokens=max_tokens,
            llm_provider=provider,
            zhihu_access_secret=env.get("ZHIHU_ACCESS_SECRET", ""),
            zhihu_api_base=env.get("ZHIHU_API_BASE", "https://developer.zhihu.com").rstrip("/"),
            zhihu_timeout_s=int(os.environ.get("ZHIHU_TIMEOUT_S") or 30),
            zhihu_min_interval_s=_float(env.get("ZHIHU_MIN_INTERVAL_S"), ZHIHU_MIN_INTERVAL_S),
            zhihu_retry_wait_s=_float(env.get("ZHIHU_RETRY_WAIT_S"), ZHIHU_RETRY_WAIT_S),
            zhihu_oauth_app_id=env.get("ZHIHU_OAUTH_APP_ID", "").strip(),
            zhihu_oauth_app_key=env.get("ZHIHU_OAUTH_APP_KEY", "").strip(),
            zhihu_oauth_redirect_uri=env.get("ZHIHU_OAUTH_REDIRECT_URI", "").strip(),
        )

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @property
    def zhihu_configured(self) -> bool:
        return bool(self.zhihu_access_secret)

    def zhihu_public(self) -> dict:
        """What may be shown about the Zhihu configuration: never the secret."""
        return {"configured": self.zhihu_configured, "api_base": self.zhihu_api_base, "timeout_s": self.zhihu_timeout_s,
                "min_interval_s": self.zhihu_min_interval_s, "retry_wait_s": self.zhihu_retry_wait_s}

    def llm_public(self) -> dict:
        """What may be shown about the model configuration: never the key."""
        return {"configured": self.llm_configured, "provider": self.llm_provider or None, "model": self.llm_model or None,
                "base_url": self.llm_base_url or None, "timeout_s": self.llm_timeout_s, "max_tokens": self.llm_max_tokens,
                "extra_body": self.llm_extra_body}


# Presets documented in README; the coding-plan endpoint is licensed for coding tools, so check its terms
# before pointing a product at it.
LLM_PRESETS = {
    "zhipu_free": {"base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash",
                   "note": "智谱开放平台 OpenAI 兼容接口。glm-4-flash 在平台标注为免费，以控制台为准"},
    "zhipu_paid": {"base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4.5-air",
                   "note": "同一个接口换付费模型即可"},
    "bailian": {"base_url": BAILIAN_PUBLIC_ENDPOINT, "model": "qwen-plus",
                "note": "阿里云百炼的 OpenAI 兼容接口（北京）。也可以直接用 BAILIAN_BASE_URL、DASHSCOPE_API_KEY、BAILIAN_MODEL 这组变量名；"
                        "思考型模型配 BAILIAN_ENABLE_THINKING=false"},
    "zhihu_direct": {"base_url": "https://developer.zhihu.com/v1", "model": "zhida-fast-1p5",
                     "note": "知乎直答。鉴权方式不同，由 app/zhihu.py 调用，不走 LLM_* 变量"},
}
