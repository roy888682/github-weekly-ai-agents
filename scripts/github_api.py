"""GitHub 에서 저장소 정보와 README 를 가져옵니다 (두 메일러의 공통 파일)."""

from __future__ import annotations

import html
import json
import re
import time
from datetime import datetime
from typing import Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from common import clean_text, drop_urls, warn

GITHUB_API = "https://api.github.com"
USER_AGENT = "github-daily-digest/2.0"


class GitHubAPIError(RuntimeError):
    """GitHub API 호출 실패. status 는 HTTP 상태 코드(연결 실패 등은 None)."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


# ── GitHub REST API ──────────────────────────────────────────────────────
def _is_rate_limited(exc: HTTPError) -> bool:
    headers = exc.headers or {}
    return exc.code == 429 or (exc.code == 403 and (
        headers.get("Retry-After") is not None or headers.get("X-RateLimit-Remaining") == "0"))


def _retry_wait(headers, attempt: int) -> float:
    headers = headers or {}
    retry_after = (headers.get("Retry-After") or "").strip()
    if retry_after.isdigit():
        return min(float(retry_after), 60.0)
    reset = (headers.get("X-RateLimit-Reset") or "").strip()
    if headers.get("X-RateLimit-Remaining") == "0" and reset.isdigit():
        return min(max(float(reset) - time.time(), 1.0) + 1.0, 60.0)
    return min(5.0 * (2 ** attempt), 60.0)


def github_get(path: str, params: Optional[dict] = None, token: str = "", *,
               accept: str = "application/vnd.github+json", raw: bool = False, retries: int = 3):
    """GitHub REST API GET. 404 는 None 을 돌려주고, 레이트 리밋·5xx·네트워크 오류는 잠시 후 재시도합니다."""
    url = f"{GITHUB_API}{path}" + (f"?{urlencode(params)}" if params else "")
    headers = {"Accept": accept, "User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for attempt in range(retries + 1):
        try:
            with urlopen(Request(url, headers=headers), timeout=30) as resp:
                body = resp.read(2_000_000)  # 아주 큰 README 대비 2MB 상한
            return body.decode("utf-8", errors="replace") if raw else json.loads(body)
        except HTTPError as exc:
            if exc.code == 404:
                return None
            if (_is_rate_limited(exc) or exc.code >= 500) and attempt < retries:
                wait = _retry_wait(exc.headers, attempt)
                warn(f"GitHub API {exc.code} 응답 — {wait:.0f}초 후 다시 시도합니다 ({path})")
                time.sleep(wait)
                continue
            detail = exc.read(300).decode("utf-8", errors="replace")
            raise GitHubAPIError(f"GitHub API 오류 {exc.code}: {path} — {detail}", status=exc.code) from exc
        except (URLError, TimeoutError) as exc:
            if attempt < retries:
                time.sleep(5.0 * (attempt + 1))
                continue
            raise GitHubAPIError(f"GitHub API 연결 실패: {path} — {exc}") from exc
    raise GitHubAPIError(f"GitHub API 재시도 횟수 초과: {path}")


def fetch_readme(full_name: str, token: str = "", fetch: Callable = github_get) -> str:
    """README 원문(마크다운)을 가져옵니다. 없거나 실패하면 빈 문자열."""
    try:
        text = fetch(f"/repos/{full_name}/readme", None, token,
                     accept="application/vnd.github.raw+json", raw=True, retries=1)
    except GitHubAPIError as exc:
        warn(f"README 를 가져오지 못했습니다({full_name}): {exc}")
        return ""
    return text or ""


def parse_github_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ── README 를 읽을 수 있는 글로 ──────────────────────────────────────────
def readme_to_text(markdown: str) -> str:
    """README 마크다운에서 코드 블록·배지·이미지·HTML 을 걷어내고 읽을 수 있는 본문만 남깁니다."""
    if not markdown:
        return ""
    text = re.sub(r"<!--.*?-->", " ", markdown.replace("\r\n", "\n").replace("\r", "\n"), flags=re.S)
    lines, in_fence = [], False
    for line in text.split("\n"):
        if line.strip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if not in_fence:
            lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"<(script|style)\b.*?</\1\s*>", " ", text, flags=re.S | re.I)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)                    # 이미지·배지
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)                   # 링크 → 텍스트
    text = re.sub(r"^\s*\[[^\]]+\]:\s*\S+.*$", "", text, flags=re.M)       # 참조형 링크 정의
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</?(?:p|div|h[1-6]|li|ul|ol|table|tr|td|th|section|details|summary|blockquote|"
                  r"picture|center|article|header|footer)\b[^>]*>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = drop_urls(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]*(?:\n[ \t]*)+", "\n\n", text)
    return text.strip()


_SKIP_LINE_RE = re.compile(r"^(#|\||=+$|-{3,}$|\*{3,}$|_{3,}$)")
_LIST_RE = re.compile(r"^([-*+]\s|\d+[.)]\s)")


def lead_paragraph(readme_text: str) -> str:
    """README 본문에서 첫 번째 '설명 문단'(제목·목록·표가 아닌 30자 이상의 문장)을 찾습니다."""
    for block in re.split(r"\n\s*\n", readme_text or ""):
        lines = [ln.strip().lstrip(">").strip() for ln in block.splitlines()]
        lines = [ln for ln in lines if ln and not _SKIP_LINE_RE.match(ln)]
        if not lines or _LIST_RE.match(lines[0]):
            continue
        paragraph = clean_text(" ".join(lines)).replace("__", "").replace("*", "").strip()
        compact = paragraph.replace(" ", "")
        if len(paragraph) >= 30 and paragraph.count("|") < 2 and sum(map(str.isalpha, compact)) >= len(compact) / 2:
            return paragraph
    return ""
