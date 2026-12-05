"""Stable evidence ids and file-system-safe names, shared by the snippet collectors and the agent's ledger.

The shapes are part of the contract between a report and its evidence: a cached report still points at the same
web result, because the id is derived from the URL alone.
"""
from __future__ import annotations

import hashlib
import re


def safe_name(value: str) -> str:
    """Usable as a file name: alphanumerics (CJK included), underscore and dash stay, everything else becomes '_'."""
    return "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in str(value))


def web_id(url: str) -> str:
    return "WEB-" + hashlib.sha1(str(url).encode("utf-8")).hexdigest()[:10]


def zhihu_id(content_id: str) -> str:
    """ZH- plus the content id. Zhihu's answer ids are signed 64-bit numbers and about half of them come back
    negative; the sign is dropped, because a doubled dash ("ZH--4315…") is one character a model miscopies
    when it cites, and +N and -N are never both ids."""
    text = re.sub(r"[^A-Za-z0-9_\-]", "", str(content_id))
    if re.fullmatch(r"-?\d{15,}", text):
        text = text.lstrip("-")
    return "ZH-" + text[-24:]
