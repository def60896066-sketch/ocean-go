"""The capability registry: which business capabilities the workbench offers, at which step of the workflow, and when.

The page draws its navigation and its step pages from this and nothing else, so adding, retiring or gradually
releasing a capability never touches the page structure. app/rules/capabilities.yaml is the only source of truth:

    enabled: false                        retire it: the page folds it away on the next load
    rollout: 30                           30% of sessions see it (a stable per-browser number decides which ones)
    OCEAN_CAPS_OFF=a,b  OCEAN_CAPS_ON=c   an override for an incident or a demo, without editing the file

`needs` names what a capability depends on (the review data, a model, the Zhihu key). A need that is not met is
reported to a seller in words, never as a stack trace.

Run `python -m app.capabilities --export` after editing the YAML: it rewrites app/static/capabilities.json, the copy
the page falls back to when the API is out of reach (the public replay site serves no live API). `--check` only says
whether that copy is current.
"""
from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path

from app.config import RULES_DIR, STATIC_DIR
from app.rule_engine import load_yaml

REGISTRY_PATH = RULES_DIR / "capabilities.yaml"
EXPORT_PATH = STATIC_DIR / "capabilities.json"
COHORT_COOKIE = "ocean_cohort"
KINDS = ("step", "workflow", "global", "reference")

# What a capability can depend on, and what to tell a seller when it is missing.
FEATURES = {
    "reviews": {"name": "评论数据", "hint": "评论数据还没准备好。在项目目录运行 python -m app.pipeline build，大约 8 分钟。"},
    "llm": {"name": "AI 写稿", "hint": "还没有接上 AI 写稿，所以只能给中文建议，不能生成外文稿。接上以后重开服务即可。"},
    "zhihu": {"name": "知乎经验", "hint": "还没有接上知乎，看不到过来人的经验。"},
}


class RegistryError(ValueError):
    """A mistake in the YAML: raised when the module is imported, so it is found before any page asks."""


class Registry:
    def __init__(self, path: Path = REGISTRY_PATH):
        raw = load_yaml(Path(path))
        self.version = int(raw.get("version") or 1)
        self.stages = [dict(row) for row in raw.get("stages") or []]
        self.handoffs = {str(key): dict(value) for key, value in (raw.get("handoffs") or {}).items()}
        self.capabilities = [dict(row) for row in raw.get("capabilities") or []]
        self._check()

    def _check(self):
        def unique(rows, label):
            seen = set()
            for row in rows:
                if row.get("id") in seen:
                    raise RegistryError(f"capabilities.yaml：{label} 的 id 重复：{row.get('id')}")
                seen.add(row.get("id"))
            return seen

        stage_ids = unique(self.stages, "stages")
        cap_ids = unique(self.capabilities, "capabilities")
        for stage in self.stages:
            if not all(stage.get(key) for key in ("name", "decision", "output")):
                raise RegistryError(f"capabilities.yaml：阶段 {stage.get('id')} 缺 name、decision 或 output")
        for cap in self.capabilities:
            where = f"capabilities.yaml：能力 {cap.get('id')}"
            kind = cap.get("kind")
            if kind not in KINDS:
                raise RegistryError(f"{where} 的 kind 不是 {KINDS}")
            if not cap.get("name"):
                raise RegistryError(f"{where} 缺 name")
            if kind == "step" and cap.get("stage") not in stage_ids:
                raise RegistryError(f"{where} 的 stage 不是已有的阶段")
            if kind == "workflow" and not cap.get("stages"):
                raise RegistryError(f"{where} 是 workflow，要列出经过的 stages")
            if set(cap.get("stages") or []) - stage_ids:
                raise RegistryError(f"{where} 的 stages 里有不存在的阶段")
            if kind == "step" and not cap.get("verb"):
                raise RegistryError(f"{where} 缺 verb（主按钮上的字）")
            unknown = set(cap.get("needs") or []) - set(FEATURES)
            if unknown:
                raise RegistryError(f"{where} 的 needs 里有不认识的依赖：{sorted(unknown)}")
            for key in ("accepts", "produces"):
                unknown = set(cap.get(key) or []) - set(self.handoffs)
                if unknown:
                    raise RegistryError(f"{where} 的 {key} 里有没有定义的交接：{sorted(unknown)}")
            rollout = cap.get("rollout", 100)
            if not isinstance(rollout, int) or isinstance(rollout, bool) or not 0 <= rollout <= 100:
                raise RegistryError(f"{where} 的 rollout 要是 0 到 100 的整数")
            if not isinstance(cap.get("enabled", True), bool):
                raise RegistryError(f"{where} 的 enabled 要是 true 或 false")

    def by_id(self, cap_id: str) -> dict | None:
        return next((cap for cap in self.capabilities if cap["id"] == cap_id), None)

    @staticmethod
    def cohort_of(cookie: str | None) -> int:
        """A number from 0 to 99 that stays with this browser; a missing or damaged cookie draws a new one."""
        if cookie and cookie.strip().isdigit() and 0 <= int(cookie) <= 99:
            return int(cookie)
        return random.randint(0, 99)

    @staticmethod
    def overrides() -> tuple[set[str], set[str]]:
        def names(variable: str) -> set[str]:
            return {part.strip() for part in (os.environ.get(variable) or "").split(",") if part.strip()}
        return names("OCEAN_CAPS_OFF"), names("OCEAN_CAPS_ON")

    def resolve(self, cohort: int, forced_off: set[str] | None = None, forced_on: set[str] | None = None) -> list[dict]:
        """Every capability with this session's `enabled`."""
        forced_off, forced_on = forced_off or set(), forced_on or set()
        rows = []
        for cap in self.capabilities:
            rollout = int(cap.get("rollout", 100))
            on = bool(cap.get("enabled", True)) and (rollout >= 100 or cohort < rollout)
            if cap["id"] in forced_off:
                on = False
            elif cap["id"] in forced_on:
                on = True
            rows.append({**cap, "enabled": on})
        return rows

    def payload(self, features: dict[str, bool], cohort: int, forced_off: set[str] | None = None, forced_on: set[str] | None = None) -> dict:
        """What /api/capabilities returns. `features` says which needs are met; no secret is in it or in the reply."""
        known = {name: bool(ready) for name, ready in features.items()}
        caps = []
        for cap in self.resolve(cohort, forced_off, forced_on):
            missing = [need for need in cap.get("needs") or [] if not known.get(need)]
            caps.append({**cap, "ready": not missing, "missing": missing})
        return {"version": self.version, "stages": self.stages,
                "handoffs": [{"id": key, **value} for key, value in self.handoffs.items()],
                "features": {name: {"ready": known.get(name, False), **FEATURES[name]} for name in FEATURES},
                "capabilities": caps}

    def export(self) -> dict:
        """The page's offline copy: the definitions as written, before any session decides what is on."""
        return {"version": self.version, "stages": self.stages,
                "handoffs": [{"id": key, **value} for key, value in self.handoffs.items()],
                "features": {name: {"ready": True, **FEATURES[name]} for name in FEATURES},
                "capabilities": [{**cap, "enabled": bool(cap.get("enabled", True))} for cap in self.capabilities]}


registry = Registry()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--check" in args:
        current = json.loads(EXPORT_PATH.read_text(encoding="utf-8")) if EXPORT_PATH.exists() else None
        if current == registry.export():
            print("app/static/capabilities.json is current")
            return 0
        print("app/static/capabilities.json is out of date: run python -m app.capabilities --export")
        return 1
    if "--export" not in args:
        print("usage: python -m app.capabilities --export | --check")
        return 2
    EXPORT_PATH.write_text(json.dumps(registry.export(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {EXPORT_PATH.name}: {len(registry.capabilities)} capabilities on {len(registry.stages)} steps")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
