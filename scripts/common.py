"""여러 파일이 함께 쓰는 작은 도구: 로그, 환경 변수, JSON 파일, 글 다듬기 (두 메일러의 공통 파일)."""

from __future__ import annotations

import html
import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
IN_ACTIONS = os.environ.get("GITHUB_ACTIONS") == "true"


# ── 로그 ─────────────────────────────────────────────────────────────────
def log(message: str) -> None:
    print(message, flush=True)


def _annotate(kind: str, message: str) -> None:
    """GitHub Actions 에서는 실행 화면에 보이는 알림으로, 내 PC 에서는 stderr 로 출력합니다."""
    if IN_ACTIONS:
        escaped = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::{kind}::{escaped}", flush=True)
    else:
        label = {"notice": "알림", "warning": "경고", "error": "오류"}[kind]
        print(f"[{label}] {message}", file=sys.stderr, flush=True)


def notice(message: str) -> None:
    _annotate("notice", message)


def warn(message: str) -> None:
    _annotate("warning", message)


def error(message: str) -> None:
    _annotate("error", message)


# ── 환경 변수와 파일 ─────────────────────────────────────────────────────
def env_str(name: str, default: str = "") -> str:
    value = os.environ.get(name, "").strip()
    return value or default  # GitHub Actions 에서 등록하지 않은 Secret 은 빈 문자열로 들어옵니다.


def load_json(path: Path) -> dict:
    """JSON 파일을 읽습니다. 없거나 깨졌으면 빈 dict."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


# ── 글 다듬기 ────────────────────────────────────────────────────────────
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.I)
_SHORTCODE_RE = re.compile(r":[a-z][a-z0-9_+\-]*:", re.I)              # :rocket: 같은 이모지 코드


def drop_urls(text: str) -> str:
    return _SHORTCODE_RE.sub(" ", _URL_RE.sub(" ", text))


def clean_text(text: Optional[str]) -> str:
    """설명문에서 URL·이모지 코드·마크다운 기호를 걷어내고 공백을 정리합니다."""
    if not text:
        return ""
    text = drop_urls(html.unescape(str(text))).replace("`", "").replace("**", "")
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    return re.sub(r"\s+", " ", text).strip()
