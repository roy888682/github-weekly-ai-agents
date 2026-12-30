"""고른 저장소 10개를 쉬운 설명과 함께 메일로 만들어 보냅니다 (두 메일러의 공통 파일).

무엇을 모아 어떤 순서로 세울지는 각 저장소의 weekly_*.py 가 정하고, 그다음 일은 여기서 합니다.
고르기 → 설명 붙이기(explain.py) → 검증 → 본문 만들기 → 저장 → 발송
"""

from __future__ import annotations

import argparse
import html
import os
import re
import smtplib
import ssl
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Callable, Iterable, Optional

from common import ROOT, clean_text, env_str, error, load_json, log, notice, save_json, warn
from explain import Explanation, Writer, make_backend
from github_api import GitHubAPIError, fetch_readme, github_get, lead_paragraph, readme_to_text

TOP_N = 10                 # 메일에 담을 저장소 수 (정확히 10개)
WINDOW_DAYS = 7            # 집계 기간: 실행 시점 기준 지난 7일
REPEAT_DAYS = 14           # 한 번 소개한 저장소는 이 기간 동안 다시 싣지 않습니다
MIN_SOURCE = 200           # 설명과 README 를 합쳐 이보다 짧으면 AI가 지어내기 쉬워 건너뜁니다
SEND_ANYWAY_HOUR = 12      # AI가 막힌 날, 이 시각(KST) 전에는 다음 실행으로 미루고 그 뒤에는 원문 소개로라도 보냅니다
SCHEDULE_LABEL = "매일 오전 3시(KST)"  # 메일 하단 안내 문구. 워크플로의 START 를 바꾸면 함께 고치세요

KST = timezone(timedelta(hours=9), "KST")
WEEKDAYS_KO = "월화수목금토일"


# ── 예외 ─────────────────────────────────────────────────────────────────
class ConfigError(RuntimeError):
    """필수 설정이 빠졌거나 잘못되었을 때."""


class DigestError(RuntimeError):
    """메일 본문이 요구사항(정확히 10개, 소개, 공식 링크)을 만족하지 못할 때."""


class Postpone(RuntimeError):
    """지금은 보낼 수 없어 다음 실행으로 미룰 때. 실패로 치지 않습니다."""


# ── 설정 ─────────────────────────────────────────────────────────────────
def env_bool(name: str, default: bool) -> bool:
    value = env_str(name).lower()
    return default if not value else value in {"1", "true", "yes", "y", "on"}


def env_int(name: str, default: int) -> int:
    value = env_str(name)
    if not value:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ConfigError(f"{name} 값은 정수여야 합니다: {value!r}") from exc


def load_dotenv(path: Path) -> None:
    """로컬 실행용 .env 파일을 읽어 환경 변수로 등록합니다(이미 있는 값은 유지)."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and not os.environ.get(key):
            os.environ[key] = value


@dataclass
class Config:
    github_token: str = ""
    mail_from: str = ""
    mail_to: list[str] = field(default_factory=list)
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    smtp_username: str = ""
    smtp_password: str = ""
    gemini_api_key: str = ""
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: str = "medium"
    max_per_owner: int = 2
    require_language: bool = True
    exclude_keywords: tuple[str, ...] = ()
    dry_run: bool = False
    output_dir: Path = ROOT / "reports"
    data_dir: Path = ROOT / "data"

    @classmethod
    def from_env(cls, dry_run: bool = False, no_llm: bool = False, output_dir: Optional[Path] = None, **extra):
        return cls(
            github_token=env_str("GITHUB_TOKEN") or env_str("GH_TOKEN"),
            mail_from=env_str("MAIL_FROM"),
            mail_to=[a.strip() for a in env_str("MAIL_TO").split(",") if a.strip()],
            smtp_host=env_str("SMTP_HOST", "smtp.gmail.com"),
            smtp_port=env_int("SMTP_PORT", 465),
            smtp_username=env_str("SMTP_USERNAME"),
            # Gmail 앱 비밀번호는 'abcd efgh ijkl mnop' 처럼 공백과 함께 표시되므로 공백을 제거합니다.
            smtp_password=env_str("SMTP_PASSWORD").replace(" ", ""),
            gemini_api_key="" if no_llm else env_str("GEMINI_API_KEY"),
            anthropic_api_key="" if no_llm else env_str("ANTHROPIC_API_KEY"),
            anthropic_model=env_str("ANTHROPIC_MODEL", "claude-opus-5-5"),
            anthropic_effort=env_str("ANTHROPIC_EFFORT", "medium"),
            max_per_owner=env_int("MAX_PER_OWNER", 2),
            require_language=env_bool("REQUIRE_LANGUAGE", True),
            exclude_keywords=tuple(k.strip().lower() for k in env_str("EXCLUDE_KEYWORDS").split(",") if k.strip()),
            dry_run=dry_run or env_bool("DRY_RUN", False),
            output_dir=Path(output_dir) if output_dir else ROOT / env_str("REPORT_DIR", "reports"),
            **extra,
        )

    def check(self) -> None:
        """메일 발송에 꼭 필요한 값을 확인합니다(시험 실행에서는 생략)."""
        if self.dry_run:
            return
        required = (
            ("MAIL_FROM", self.mail_from),
            ("MAIL_TO", self.mail_to),
            ("SMTP_PASSWORD (GitHub Secret 이름: GMAIL_APP_PASSWORD)", self.smtp_password),
        )
        missing = [name for name, value in required if not value]
        if missing:
            raise ConfigError("메일 발송에 필요한 설정이 없습니다: " + ", ".join(missing)
                              + " — README.md 의 'Secrets 등록' 단계를 확인하세요.")
        pattern = re.compile(r"[^@\s,]+@[^@\s,]+\.[^@\s,]+")
        bad = [a for a in [self.mail_from, *self.mail_to] if not pattern.fullmatch(a)]
        if bad:
            raise ConfigError("이메일 주소 형식이 올바르지 않습니다: " + ", ".join(mask_email(b) for b in bad))


# ── 고르기 ───────────────────────────────────────────────────────────────
@dataclass
class Candidate:
    """순위대로 들어오는 후보 하나."""
    repo: dict             # GitHub 저장소 정보
    score: int             # 순위를 정한 별 수
    meta: list[str]        # 이름 아래에 보여 줄 말


@dataclass
class Entry:
    """메일에 실리는 한 칸."""
    rank: int
    name: str
    full_name: str
    url: str
    score: int
    meta: list[str]
    original: str                              # 만든 사람이 쓴 소개(원문)
    explanation: Optional[Explanation] = None  # AI를 쓰지 못한 날은 None
    homepage: str = ""


def safe_homepage(value: Optional[str], repo_url: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if not re.match(r"https?://", value, re.I):
        if not re.match(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:/|$)", value):
            return ""  # 'example.com' 처럼 도메인 형태일 때만 https:// 를 붙여 사용
        value = "https://" + value
    if not re.fullmatch(r"https?://[^\s<>\"'`]+", value):
        return ""
    if value.rstrip("/").lower() == repo_url.rstrip("/").lower():
        return ""
    return value


def pick(candidates: Iterable[Candidate], cfg: Config, recent: set[str], writer: Writer,
         readme_of: Callable[[str], str]) -> list[Entry]:
    """순위대로 보면서 아직 소개하지 않은 저장소를 TOP_N 개까지 고르고 쉬운 설명을 붙입니다."""
    entries: list[Entry] = []
    per_owner: Counter = Counter()
    seen: set[str] = set()
    for candidate in candidates:
        repo = candidate.repo
        full_name = repo["full_name"]
        owner = full_name.split("/")[0].lower()
        if full_name in seen:
            continue
        seen.add(full_name)
        if full_name in recent:
            log(f"  - 제외 {full_name}: 최근 {REPEAT_DAYS}일 안에 소개함")
            continue
        if cfg.max_per_owner > 0 and per_owner[owner] >= cfg.max_per_owner:
            log(f"  - 제외 {full_name}: 같은 소유자 최대 {cfg.max_per_owner}개 제한")
            continue
        readme = readme_to_text(readme_of(full_name))
        description = clean_text(repo.get("description"))
        original = description or lead_paragraph(readme)
        if not original or len(description) + len(readme) < MIN_SOURCE:
            log(f"  - 제외 {full_name}: 설명할 자료가 거의 없음")
            continue
        explanation = writer.explain(full_name, description, readme)
        if explanation is None and not writer.trouble:
            log(f"  - 제외 {full_name}: 쉬운 설명을 제대로 쓰지 못함")
            continue
        per_owner[owner] += 1
        url = repo.get("html_url") or f"https://github.com/{full_name}"
        entries.append(Entry(
            rank=len(entries) + 1, name=repo.get("name") or full_name.split("/")[-1], full_name=full_name, url=url,
            score=candidate.score, meta=candidate.meta, original=original, explanation=explanation,
            homepage=safe_homepage(repo.get("homepage"), url)))
        log(f"[{len(entries):>2}/{TOP_N}] {full_name} ★{candidate.score:,} — "
            + (f"설명 {explanation.writer}" if explanation else "원문 소개만"))
        if len(entries) == TOP_N:
            break
    return entries


# ── 검증 ─────────────────────────────────────────────────────────────────
_GITHUB_REPO_URL_RE = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


def validate_entries(entries: list[Entry]) -> None:
    """메일을 만들기 전 관문: 정확히 10개이고 이름, 소개, 공식 링크가 모두 있어야 합니다."""
    problems = []
    if len(entries) != TOP_N:
        problems.append(f"고른 저장소가 {len(entries)}개입니다(정확히 {TOP_N}개 필요). "
                        "EXCLUDE_KEYWORDS·MAX_PER_OWNER 같은 필터를 완화해 보세요.")
    names = [e.full_name for e in entries]
    if len(set(names)) != len(names):
        problems.append("중복된 저장소가 있습니다.")
    for e in entries:
        if not e.name.strip() or not e.original.strip():
            problems.append(f"{e.rank}번 {e.full_name}: 이름이나 소개가 비어 있습니다.")
        if e.score < 1:
            problems.append(f"{e.rank}번 {e.full_name}: 별 수가 없습니다.")
        if not _GITHUB_REPO_URL_RE.fullmatch(e.url):
            problems.append(f"{e.rank}번 {e.full_name}: 공식 링크가 올바르지 않습니다: {e.url!r}")
    if problems:
        raise DigestError("메일 본문 검증 실패 — 메일을 보내지 않습니다.\n" + "\n".join(problems))


def validate_markdown(markdown: str) -> None:
    """마크다운에 항목 제목과 공식 링크가 정확히 10개씩 있고 코드 펜스가 닫혀 있는지 확인합니다."""
    headings = re.findall(r"^## \d+\. \S", markdown, flags=re.M)
    links = re.findall(r"^- 공식 링크: <https://github\.com/[^>\s]+>$", markdown, flags=re.M)
    problems = []
    if len(headings) != TOP_N:
        problems.append(f"항목 제목이 {len(headings)}개입니다.")
    if len(links) != TOP_N:
        problems.append(f"공식 링크가 {len(links)}개입니다.")
    if markdown.count("```") % 2:
        problems.append("닫히지 않은 코드 블록이 있습니다.")
    if problems:
        raise DigestError("마크다운 검증 실패: " + " ".join(problems))


# ── 본문 만들기 ──────────────────────────────────────────────────────────
@dataclass
class Page:
    """메일마다 다른 문구."""
    sender: str            # 보낸 사람 이름
    subject: str           # 제목. {} 자리에 날짜가 들어갑니다
    title: str
    intro: list[str]       # 머리말 문단


WHAT, EXAMPLE, WHY = "어떤 프로그램인가요?", "이렇게 써요 (예제)", "왜 인기일까요? (추측)"
STAR_NOTE = ("GitHub(깃허브)는 전 세계 사람들이 만든 프로그램을 올려 두고 함께 쓰는 사이트예요. "
             "별(★)은 유튜브의 '좋아요'와 비슷해서, 많을수록 관심을 많이 받았다는 뜻이에요.")
SAFETY_NOTE = ("별 수로 자동으로 고른 목록이라, 안전한 프로그램인지까지는 확인하지 못했어요. "
               "내려받기 전에 만든 사람과 내용을 꼭 확인하세요.")
_MD_SPECIAL_RE = re.compile(r"([\\`*_\[\]<>|~#])")


def md_escape(text: str) -> str:
    """저장소 이름이나 설명이 마크다운 문법으로 해석되지 않도록 이스케이프합니다."""
    escaped = _MD_SPECIAL_RE.sub(r"\\\1", text)
    escaped = re.sub(r"^([-+])(\s)", r"\\\1\2", escaped)          # 줄 앞 '- ' '+ ' → 목록 방지
    return re.sub(r"^(\d+)([.)])(\s)", r"\1\\\2\3", escaped)      # 줄 앞 '1. ' → 번호 목록 방지


def fmt_kst(dt: datetime) -> str:
    local = dt.astimezone(KST)
    return f"{local:%Y-%m-%d}({WEEKDAYS_KO[local.weekday()]}) {local:%H:%M}"


def shorten(text: str, limit: int = 300) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def one_liner(e: Entry) -> str:
    return e.explanation.tagline if e.explanation else shorten(e.original, 80)


def footer_lines(entries: list[Entry], now: datetime) -> list[str]:
    writers = sorted({e.explanation.writer for e in entries if e.explanation})
    lines = []
    if writers:
        lines.append(f"설명과 예제는 프로그램을 만든 사람의 소개글을 AI({', '.join(writers)})가 읽고 쉽게 풀어 쓴 글이에요. "
                     "예제에 나오는 사람과 상황은 이해를 돕기 위해 지어낸 것이고, 인기 이유는 추측이에요.")
    return [*lines, SAFETY_NOTE,
            f"{SCHEDULE_LABEL}에 GitHub이 자동으로 보내는 메일이에요. GitHub 사정으로 몇 시간 늦을 수 있어요. (만든 시각 {fmt_kst(now)})"]


def render_markdown(page: Page, entries: list[Entry], now: datetime, notes: list[str]) -> str:
    since = now - timedelta(days=WINDOW_DAYS)
    out = [f"# {page.title}", ""]
    for line in [*page.intro, STAR_NOTE]:
        out += [md_escape(line), ""]
    for note in notes:
        out += [f"> {md_escape(note)}", ""]
    out += [f"집계 기간: {fmt_kst(since)}부터 {fmt_kst(now)}까지 (KST)", "", "**한눈에 보기**", ""]
    out += [f"{e.rank}. **{md_escape(e.name)}**: {md_escape(one_liner(e))}" for e in entries]
    out.append("")
    for e in entries:
        x = e.explanation
        out += ["---", "", f"## {e.rank}. {md_escape(e.name)}", ""]
        if x:
            out += [f"**{md_escape(x.tagline)}**", "", " · ".join(map(md_escape, e.meta)), "", f"### {WHAT}", ""]
            for paragraph in x.what:
                out += [md_escape(paragraph), ""]
            out += [f"### {EXAMPLE}", "", md_escape(x.situation), ""]
            out += [f"{n}. {md_escape(step)}" for n, step in enumerate(x.steps, 1)]
            out += ["", f"**결과:** {md_escape(x.result)}", "", f"### {WHY}", ""]
            out += [f"- {md_escape(reason)}" for reason in x.reasons]
        else:
            out += [" · ".join(map(md_escape, e.meta)), "", f"원문 소개: {md_escape(shorten(e.original))}"]
        out += ["", f"- 공식 링크: <{e.url}>"]
        if e.homepage:
            out.append(f"- 홈페이지: <{e.homepage}>")
        out.append("")
    out += ["---", ""]
    for line in footer_lines(entries, now):
        out += [md_escape(line), ""]
    return "\n".join(out)


LINK = "color:#0969da;text-decoration:none;"


def _linked(text: str) -> str:
    """안내 문구 속 주소를 누를 수 있는 링크로 바꿉니다."""
    return re.sub(r"https://[^\s<>\"']+", lambda m: f'<a href="{m[0]}" style="{LINK}">{m[0]}</a>', html.escape(text))


def _card_html(e: Entry) -> str:
    esc, x = html.escape, e.explanation
    p = '<p style="font-size:16px;line-height:1.75;margin:0 0 10px;">'
    h3 = '<h3 style="font-size:16px;line-height:1.4;color:#0550ae;margin:20px 0 8px;">'
    items = 'style="font-size:16px;line-height:1.75;margin:0 0 10px;padding-left:24px;"'
    parts = [f'<h2 style="font-size:21px;line-height:1.35;margin:0 0 6px;">{e.rank}. '
             f'<a href="{esc(e.url)}" style="color:#1f2328;text-decoration:none;">{esc(e.name)}</a></h2>']
    if x:
        parts.append(f'<div style="font-size:16px;font-weight:bold;line-height:1.5;margin:0 0 4px;">{esc(x.tagline)}</div>')
    parts.append(f'<div style="font-size:13px;color:#59636e;margin:0 0 8px;">{esc(" · ".join(e.meta))}</div>')
    if x:
        parts += [f"{h3}{WHAT}</h3>", *(f"{p}{esc(paragraph)}</p>" for paragraph in x.what),
                  f"{h3}{EXAMPLE}</h3>",
                  '<div style="background:#f6f8fa;border-radius:8px;padding:14px 16px 4px;">',
                  f"{p}{esc(x.situation)}</p>",
                  f"<ol {items}>" + "".join(f"<li>{esc(step)}</li>" for step in x.steps) + "</ol>",
                  f"{p}<b>결과:</b> {esc(x.result)}</p></div>",
                  f"{h3}{WHY}</h3>",
                  f"<ul {items}>" + "".join(f"<li>{esc(reason)}</li>" for reason in x.reasons) + "</ul>"]
    else:
        parts.append(f"{p}원문 소개: {esc(shorten(e.original))}</p>")
    links = f'공식 링크: <a href="{esc(e.url)}" style="{LINK}">{esc(e.url)}</a>'
    if e.homepage:
        links += f'<br>홈페이지: <a href="{esc(e.homepage)}" style="{LINK}">{esc(e.homepage)}</a>'
    parts.append(f'<div style="font-size:14px;line-height:1.7;margin:12px 0 0;">{links}</div>')
    return ('<div style="background:#ffffff;border:1px solid #d1d9e0;border-radius:10px;padding:18px 18px 16px;margin:0 0 16px;">'
            + "\n".join(parts) + "</div>")


def render_html(page: Page, entries: list[Entry], now: datetime, notes: list[str]) -> str:
    esc = html.escape
    since = now - timedelta(days=WINDOW_DAYS)
    font = "-apple-system,BlinkMacSystemFont,'Segoe UI','Apple SD Gothic Neo','Malgun Gothic',sans-serif"
    out = [
        '<!DOCTYPE html>\n<html lang="ko">\n<head>\n<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(page.title)}</title>\n</head>",
        '<body style="margin:0;padding:0;background:#f6f8fa;">',
        f'<div style="max-width:680px;margin:0 auto;padding:24px 12px;font-family:{font};color:#1f2328;">',
        f'<h1 style="font-size:24px;line-height:1.3;margin:0 0 12px;">{esc(page.title)}</h1>',
        *(f'<p style="font-size:15px;line-height:1.7;margin:0 0 8px;">{esc(line)}</p>' for line in [*page.intro, STAR_NOTE]),
        *('<p style="font-size:14px;line-height:1.7;background:#fff8c5;border-radius:8px;padding:10px 12px;margin:0 0 8px;">'
          f"{_linked(note)}</p>" for note in notes),
        f'<p style="font-size:13px;color:#59636e;margin:0 0 14px;">집계 기간: {fmt_kst(since)}부터 {fmt_kst(now)}까지 (KST)</p>',
        '<div style="background:#ffffff;border:1px solid #d1d9e0;border-radius:10px;padding:14px 16px;margin:0 0 16px;'
        'font-size:15px;line-height:1.8;"><b>한눈에 보기</b>',
        *(f"<br>{e.rank}. <b>{esc(e.name)}</b>: {esc(one_liner(e))}" for e in entries),
        "</div>",
        *map(_card_html, entries),
        '<p style="font-size:13px;line-height:1.7;color:#59636e;margin:18px 0 0;">'
        + "<br>".join(map(esc, footer_lines(entries, now))) + "</p>",
        "</div>\n</body>\n</html>\n",
    ]
    return "\n".join(out)


# ── 저장과 발송 ──────────────────────────────────────────────────────────
def write_reports(output_dir: Path, stamp: str, markdown: str, html_body: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f"{stamp}.md").write_text(markdown, encoding="utf-8", newline="\n")
    (output_dir / f"{stamp}.html").write_text(html_body, encoding="utf-8", newline="\n")


def write_step_summary(markdown: str) -> None:
    """GitHub Actions 실행 화면(Summary)에 리포트를 표시합니다."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(markdown + "\n")


def set_output(**values: str) -> None:
    """워크플로의 다음 단계가 읽을 값을 넘깁니다."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.writelines(f"{key}={value}\n" for key, value in values.items())


def mask_email(address: str) -> str:
    """로그에 주소가 그대로 남지 않도록 가립니다. 예: user@example.com → u****@example.com"""
    local, _, domain = address.partition("@")
    return f"{local[:1]}****@{domain}" if domain else "****"


def send_email(cfg: Config, sender: str, subject: str, text_body: str, html_body: str) -> None:
    """Gmail SMTP(기본 smtp.gmail.com:465, SSL)로 텍스트+HTML 메일을 보냅니다. 연결이 끊기면 두 번 더 해 봅니다."""
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = Address(display_name=sender, addr_spec=cfg.mail_from)
    msg["To"] = ", ".join(cfg.mail_to)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=cfg.mail_from.split("@")[-1])
    msg.set_content(text_body)                      # 텍스트 파트: 마크다운 원문
    msg.add_alternative(html_body, subtype="html")  # HTML 파트: 메일 앱에서 보이는 본문

    context = ssl.create_default_context()
    for attempt in range(3):
        try:
            if cfg.smtp_port == 465:
                server = smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, timeout=60, context=context)
            else:
                server = smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=60)
                server.starttls(context=context)
            with server:
                server.login(cfg.smtp_username or cfg.mail_from, cfg.smtp_password)
                server.send_message(msg)
            return
        except smtplib.SMTPAuthenticationError:
            raise
        except (smtplib.SMTPException, OSError) as exc:
            if attempt == 2:
                raise
            warn(f"메일 서버에 연결하지 못해 잠시 뒤 다시 보냅니다({type(exc).__name__})")
            time.sleep(20)


def deliver(cfg: Config, page: Page, stamp: str) -> None:
    """만들어 둔 리포트를 메일로 보냅니다."""
    subject = page.subject.format(stamp)
    bodies = [(cfg.output_dir / f"{stamp}.{kind}").read_text(encoding="utf-8") for kind in ("md", "html")]
    send_email(cfg, page.sender, subject, *bodies)
    notice(f"메일 발송 완료: {subject} → {', '.join(mask_email(a) for a in cfg.mail_to)}")


# ── 전체 흐름 ────────────────────────────────────────────────────────────
def build(cfg: Config, page: Page, collect: Callable, now: Optional[datetime] = None,
          fetch: Callable = github_get, backend=None) -> str:
    """오늘의 리포트를 만들어 저장하고 파일 이름(날짜, 시험이면 test)을 돌려줍니다.

    collect(cfg, now, fetch) 는 순위대로 늘어놓은 Candidate 들과, 고른 결과를 받아 덧붙일 안내 문구를 돌려주는 함수를 돌려줍니다.
    """
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(KST).date()
    candidates, notes_for = collect(cfg, now, fetch)

    introduced = load_json(cfg.data_dir / "introduced.json")   # 저장소 → 소개한 날
    introduced = {name: day for name, day in introduced.items()
                  if day != today.isoformat() and (today - date.fromisoformat(day)).days < REPEAT_DAYS}
    writer = Writer(backend or make_backend(cfg), cfg.data_dir / "explanations.json", today)
    entries = pick(candidates, cfg, set(introduced), writer, lambda name: fetch_readme(name, cfg.github_token, fetch))
    writer.review()
    if writer.backend:
        notice("AI 응답: " + (", ".join(f"{name} {count}번" for name, count in writer.backend.record.items()) or "새로 쓴 설명 없음"))

    bare = sum(e.explanation is None for e in entries)
    if bare and writer.retry and not cfg.dry_run and now.astimezone(KST).hour < SEND_ANYWAY_HOUR:
        raise Postpone(f"{len(entries) - bare}개까지 설명을 썼고, 나머지는 다음 실행에서 이어서 씁니다. {writer.trouble}")
    validate_entries(entries)

    notes = notes_for(entries)
    if writer.trouble:   # 열쇠가 없는데 써 둔 설명으로 다 채운 날에도, 다음 메일을 위해 안내는 남깁니다
        about = f"오늘은 {bare}개에 쉬운 설명을 붙이지 못해 원문 소개를 실었어요. " if bare else "오늘 설명은 미리 써 둔 것이에요. "
        notes.append(about + writer.trouble)
    markdown = render_markdown(page, entries, now, notes)
    html_body = render_html(page, entries, now, notes)
    validate_markdown(markdown)
    if (size := len(html_body.encode())) > 100_000:
        warn(f"본문이 {size:,}바이트입니다. Gmail 은 102KB 가 넘는 메일의 뒷부분을 접습니다.")

    stamp = "test" if cfg.dry_run else today.isoformat()
    write_reports(cfg.output_dir, stamp, markdown, html_body)
    write_step_summary(markdown)
    if not cfg.dry_run:
        save_json(cfg.data_dir / "introduced.json", introduced | {e.full_name: today.isoformat() for e in entries})
    log(f"리포트 저장: {cfg.output_dir / stamp}.md / .html ({size:,}바이트)")
    return stamp


def main(page: Page, collect: Callable, argv: Optional[list[str]] = None, config: type[Config] = Config) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # Windows 콘솔에서도 한글·기호가 깨지지 않도록
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description=page.title)
    parser.add_argument("--dry-run", action="store_true", help="시험: 메일을 보내지 않고 reports/test.md 만 만듭니다.")
    parser.add_argument("--build-only", action="store_true", help="오늘 리포트를 만들기만 하고 보내지 않습니다.")
    parser.add_argument("--send", metavar="날짜", help="만들어 둔 리포트(예: 2026-12-30)를 보내기만 합니다.")
    parser.add_argument("--no-llm", action="store_true", help="AI 키가 있어도 쓰지 않고 원문 소개만 싣습니다.")
    parser.add_argument("--output-dir", type=Path, default=None, help="결과 저장 폴더 (기본값: reports/)")
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")
    try:
        cfg = config.from_env(dry_run=args.dry_run, no_llm=args.no_llm, output_dir=args.output_dir)
        cfg.check()
        stamp = args.send or build(cfg, page, collect)
        set_output(ready="true", report=stamp)
        if not (args.build_only or cfg.dry_run):
            deliver(cfg, page, stamp)
    except Postpone as exc:
        warn(f"오늘 메일을 다음 실행으로 미룹니다. {exc}")
        set_output(ready="false")
    except smtplib.SMTPAuthenticationError:
        error("Gmail 로그인에 실패했습니다. 발신 계정의 2단계 인증과 앱 비밀번호(GMAIL_APP_PASSWORD)를 확인하세요.")
        return 1
    except (ConfigError, DigestError, GitHubAPIError, smtplib.SMTPException, OSError) as exc:
        error(f"{type(exc).__name__}: {exc}")
        return 1
    return 0
