#!/usr/bin/env python3
"""인기 AI 에이전트 TOP 10 — 매일 보내는 메일.

AI 에이전트 저장소를 모아 지난 7일 동안 새로 받은 별(스타) 수 순으로 세우고, 최근에 소개하지 않은 10개를 골라
초등학생도 이해할 수 있는 설명, 예제, 인기 이유(추측)를 붙여 보냅니다. 설명 쓰기와 발송은 digest.py 가 합니다.

    python scripts/weekly_ai_agents.py              # 고르기 → 설명 쓰기 → 메일 발송
    python scripts/weekly_ai_agents.py --dry-run    # 시험: 메일 없이 reports/test.md 만 만들기

설정(환경 변수)은 README.md 의 '환경 변수' 표를 참고하세요.
"""

from __future__ import annotations

import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

import digest
from common import load_json, log, save_json
from digest import KST, REPEAT_DAYS, TOP_N, WINDOW_DAYS, Candidate, Config, Postpone, env_int
from github_api import github_get, parse_github_time

PAGE = digest.Page(
    sender="GitHub AI 에이전트 트렌드",
    subject=f"[GitHub AI 에이전트 데일리 트렌드] {{}} 인기 AI 에이전트 TOP {TOP_N}",
    title=f"오늘의 인기 AI 에이전트 TOP {TOP_N}",
    intro=["AI 에이전트는 부탁한 일을 스스로 여러 단계로 나눠 끝까지 해 주는 AI예요. 물어본 것에 대답만 하는 챗봇과 달리, "
           "파일을 고치거나 인터넷을 찾아보는 일까지 직접 해요.",
           f"지난 {WINDOW_DAYS}일 동안 GitHub에서 별(★)을 새로 많이 받은 AI 에이전트와 관련 도구 {TOP_N}개예요. "
           f"최근 {REPEAT_DAYS}일 안에 소개한 것은 빼고 골라서 날마다 다른 것이 나와요."],
)


@dataclass
class AgentConfig(Config):
    min_stars: int = 50     # 누적 별이 이보다 적은 저장소는 후보로 모으지 않습니다

    @classmethod
    def from_env(cls, **kwargs):
        return super().from_env(**kwargs, min_stars=env_int("MIN_STARS", 50))


# ── 모으기 ───────────────────────────────────────────────────────────────
# AI 에이전트 후보를 모으는 GitHub 검색어 (검색어마다 누적 별 순 상위 100개).
# {pushed}: 집계 시작일(이번 주에 업데이트된 저장소), {created}: 30일 전(최근에 새로 나온 저장소)
CANDIDATE_QUERIES = (
    "topic:ai-agents pushed:>={pushed}",
    "topic:ai-agent pushed:>={pushed}",
    "topic:agentic-ai pushed:>={pushed}",
    "topic:llm-agent pushed:>={pushed}",
    "topic:autonomous-agents pushed:>={pushed}",
    "topic:multi-agent pushed:>={pushed}",
    "topic:agent-framework pushed:>={pushed}",
    "topic:coding-agent pushed:>={pushed}",
    "topic:agents pushed:>={pushed}",
    '"ai agent" in:name,description pushed:>={pushed}',
    '"ai agents" in:name,description pushed:>={pushed}',
    "agentic in:name,description pushed:>={pushed}",
    "agent in:name,description,topics created:>={created}",
)


def search_candidates(now: datetime, cfg: AgentConfig, fetch: Callable = github_get,
                      sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    """여러 검색어로 AI 에이전트 후보 저장소를 모으고 중복을 제거합니다."""
    pushed = (now - timedelta(days=WINDOW_DAYS + 1)).astimezone(timezone.utc).strftime("%Y-%m-%d")
    created = (now - timedelta(days=30)).astimezone(timezone.utc).strftime("%Y-%m-%d")
    interval = 2.2 if cfg.github_token else 6.5   # 검색 API 한도: 인증 30회/분, 비인증 10회/분
    found: dict[str, dict] = {}
    for index, template in enumerate(CANDIDATE_QUERIES, 1):
        if index > 1:
            sleep(interval)
        query = f"{template.format(pushed=pushed, created=created)} stars:>={cfg.min_stars} archived:false is:public"
        data = fetch("/search/repositories",
                     {"q": query, "sort": "stars", "order": "desc", "per_page": 100}, cfg.github_token) or {}
        items = data.get("items") or []
        before = len(found)
        for repo in items:
            found.setdefault(repo["full_name"], repo)
        log(f"  검색 {index:>2}/{len(CANDIDATE_QUERIES)} {query.split(' stars:')[0]} → {len(items)}개 (새 후보 {len(found) - before}개)")
    return list(found.values())


# ── AI 에이전트 판별 ─────────────────────────────────────────────────────
AGENT_TOPICS = frozenset({
    "ai-agent", "ai-agents", "agentic", "agentic-ai", "agentic-workflow", "agentic-framework",
    "llm-agent", "llm-agents", "autonomous-agent", "autonomous-agents", "multi-agent", "multi-agents",
    "multi-agent-system", "multi-agent-systems", "agent-framework", "agents-framework",
    "ai-agent-framework", "ai-agents-framework", "coding-agent", "coding-agents", "browser-agent",
    "computer-use", "computer-use-agent", "swe-agent",
})
GENERIC_AGENT_TOPICS = frozenset({"agent", "agents"})
AI_TOPICS = frozenset({
    "ai", "llm", "llms", "gpt", "chatgpt", "openai", "claude", "anthropic", "gemini", "deepseek", "qwen",
    "ollama", "langchain", "langgraph", "generative-ai", "genai", "large-language-models",
    "artificial-intelligence", "machine-learning", "deep-learning", "mcp", "rag", "ai-assistant",
})
_AI_WORD = r"(?:ai|llms?|gpt|claude|openai|gemini|anthropic|deepseek|language models?)"
_AI_WORD_RE = re.compile(rf"\b{_AI_WORD}\b", re.I)
_AGENT_TEXT_RE = re.compile(
    rf"\b(?:{_AI_WORD}|autonomous|agentic|multi ?agent|coding|browser|research|computer use)[ ]agents?\b"
    rf"|\bagentic\b"
    rf"|\bagents?\b[^.]{{0,60}}\b{_AI_WORD}\b"
    rf"|\b{_AI_WORD}\b[^.]{{0,60}}\bagents?\b",
    re.I,
)
_NON_PROGRAM_RE = re.compile(
    r"curated list|awesome list|list of awesome|\bcourses?\b|\btutorials?\b|for beginners|\bcurriculum\b"
    r"|\blessons?\b|\bhandbook\b|\bcookbook\b|\broadmap\b|\binterview\b|cheat ?sheet|paper list"
    r"|reading list|\bsystem prompts?\b|prompts? collection|\bbook\b",
    re.I,
)


def _plain(text: str) -> str:
    return re.sub(r"[-_]+", " ", text or "")


def is_ai_agent(repo: dict) -> bool:
    """토픽·이름·설명으로 AI 에이전트(에이전트 앱·프레임워크·코딩/브라우저 에이전트 등)인지 판단합니다."""
    topics = {str(t).lower() for t in (repo.get("topics") or [])}
    if topics & AGENT_TOPICS:
        return True
    text = f"{_plain(repo.get('name') or '')} {_plain(repo.get('description') or '')}"
    if topics & GENERIC_AGENT_TOPICS and (topics & AI_TOPICS or _AI_WORD_RE.search(text)):
        return True
    return bool(_AGENT_TEXT_RE.search(text))


def exclusion_reason(repo: dict, cfg: Config) -> Optional[str]:
    """후보에서 뺄 이유를 돌려줍니다(없으면 None)."""
    if repo.get("fork"):
        return "포크"
    if repo.get("archived") or repo.get("disabled"):
        return "보관/비활성"
    if cfg.require_language and not repo.get("language"):
        return "코드 언어 미검출"
    if not is_ai_agent(repo):
        return "AI 에이전트 아님"
    name = repo.get("name") or ""
    text = f"{_plain(name)} {_plain(repo.get('description') or '')}"
    if re.match(r"awesome(?:[-_.]|$)", name, re.I) or _NON_PROGRAM_RE.search(text):
        return "강좌·목록·자료 모음"
    haystack = f"{repo.get('full_name', '')} {repo.get('description') or ''}".lower()
    for keyword in cfg.exclude_keywords:
        if keyword in haystack:
            return f"제외 키워드({keyword})"
    return None


# ── 별 세기 ──────────────────────────────────────────────────────────────
# GitHub 은 '지난 7일 동안 받은 별'을 알려 주지 않습니다. 그래서 날마다 별 수를 data/stars/날짜.json 에 적어 두고
# 7일 전 기록과 비교해 늘어난 만큼을 셉니다.
WINDOW = timedelta(days=WINDOW_DAYS)
MIN_AGE = timedelta(hours=12)   # 이보다 최근 기록은 비교 구간이 너무 짧아 쓰지 않습니다
MAX_AGE = timedelta(days=14)    # 이보다 오래된 기록은 쓰지 않고 지웁니다


def star_count(repo: dict) -> int:
    return int(repo.get("stargazers_count") or 0)


def load_records(folder: Path, now: datetime) -> list[tuple[datetime, dict[str, int]]]:
    """비교에 쓸 수 있는 날짜의 기록만 (적은 시각, 저장소별 별 수)로 돌려줍니다."""
    records = [(parse_github_time(r["at"]), r["stars"]) for r in map(load_json, folder.glob("*.json")) if r]
    return [(at, stars) for at, stars in records if MIN_AGE <= now - at <= MAX_AGE]


def save_record(folder: Path, now: datetime, repos: list[dict]) -> None:
    """오늘 별 수를 적고 오래된 기록을 지웁니다. 오늘 기록이 이미 있으면 그대로 둡니다."""
    today = now.astimezone(KST).date()
    path = folder / f"{today}.json"
    if not path.exists():
        save_json(path, {"at": now.isoformat(timespec="seconds"),
                         "stars": {repo["full_name"]: star_count(repo) for repo in sorted(repos, key=lambda r: r["full_name"])}})
    for old in folder.glob("*.json"):
        if old.stem < str(today - MAX_AGE):
            old.unlink()


def weekly_gain(repo: dict, records: list[tuple[datetime, dict[str, int]]], now: datetime) -> Optional[tuple[int, bool]]:
    """지난 7일 동안 새로 받은 별 수와, 어림한 값인지를 돌려줍니다. 비교할 기록이 없으면 None."""
    if parse_github_time(repo["created_at"]) >= now - WINDOW:
        return star_count(repo), False    # 7일 안에 새로 생긴 저장소는 누적 별이 곧 새로 받은 별입니다
    known = [(abs(now - at - WINDOW), now - at, stars[repo["full_name"]]) for at, stars in records if repo["full_name"] in stars]
    if not known:
        return None
    gap, age, before = min(known)         # 7일 전에 가장 가까운 기록
    return round(max(0, star_count(repo) - before) * (WINDOW / age)), gap > timedelta(days=1)


def collect(cfg: AgentConfig, now: datetime, fetch: Callable,
            sleep: Callable[[float], None] = time.sleep) -> tuple[list[Candidate], Callable]:
    """지난 7일 동안 새로 받은 별이 많은 순으로 후보를 세웁니다."""
    repos, excluded = [], Counter()
    for repo in search_candidates(now, cfg, fetch, sleep):
        if reason := exclusion_reason(repo, cfg):
            excluded[reason] += 1
        else:
            repos.append(repo)
    log("  제외: " + ", ".join(f"{reason} {count}곳" for reason, count in excluded.most_common()))

    folder = cfg.data_dir / "stars"
    records = load_records(folder, now)
    save_record(folder, now, repos)
    if not records:
        raise Postpone("별이 얼마나 늘었는지 비교할 기록이 아직 없습니다. 오늘 별 수를 적어 두었으니 12시간 뒤 실행부터 메일을 보냅니다.")

    candidates, estimated, unknown = [], set(), 0
    for repo in repos:
        gain = weekly_gain(repo, records, now)
        if gain is None:
            unknown += 1
            continue
        weekly, rough = gain
        if weekly < 1:
            continue
        if rough:
            estimated.add(repo["full_name"])
        created = parse_github_time(repo["created_at"]).astimezone(KST)
        candidates.append(Candidate(repo, weekly, [
            f"지난 {WINDOW_DAYS}일 동안 받은 별(★) {'약 ' if rough else ''}{weekly:,}개",
            f"{created.month}월 {created.day}일에 처음 공개" if created >= now - WINDOW else f"지금까지 모두 {star_count(repo):,}개"]))
    candidates.sort(key=lambda c: (c.score, star_count(c.repo)), reverse=True)
    log(f"  후보 {len(repos)}곳 중 {len(candidates)}곳의 별을 셌고, {unknown}곳은 비교할 기록이 없어 내일부터 셉니다")

    def notes(entries: list[digest.Entry]) -> list[str]:
        if estimated.isdisjoint(e.full_name for e in entries):
            return []
        return ["'약'이라고 적은 별 수는 7일 전 기록이 없어서 다른 날의 기록으로 어림한 값이에요."]

    return candidates, notes


if __name__ == "__main__":
    sys.exit(digest.main(PAGE, collect, config=AgentConfig))
