"""weekly_ai_agents.py 단위 테스트 — 네트워크 없이 가짜 GitHub·Claude·SMTP 로 검증합니다.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import weekly_ai_agents as wa  # noqa: E402

NOW = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)  # = 2026-12-02(수) 03:00 KST (정기 실행 시각)
SINCE = NOW - timedelta(days=7)


def setUpModule():
    # 테스트가 GitHub Actions 안에서 돌 때도 ::warning:: 주석이나 Job Summary 를 남기지 않도록 합니다.
    for patcher in (mock.patch.object(wa, "IN_ACTIONS", False),
                    mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""})):
        patcher.start()
        unittest.addModuleCleanup(patcher.stop)


@contextlib.contextmanager
def quiet():
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        yield


def make_repo(i: int, **overrides) -> dict:
    owner = overrides.pop("owner", f"owner{i}")
    name = overrides.pop("name", f"agent-{i}")
    repo = {
        "full_name": f"{owner}/{name}",
        "name": name,
        "html_url": f"https://github.com/{owner}/{name}",
        "description": f"An autonomous AI agent number {i} that automates developer workflows with LLM tools.",
        "language": "Python",
        "stargazers_count": 5000 - i * 10,
        "forks_count": 120,
        "topics": ["ai-agents", "llm"],
        "created_at": "2026-10-01T00:00:00Z",
        "homepage": "",
        "license": {"spdx_id": "MIT"},
        "fork": False,
        "archived": False,
        "disabled": False,
    }
    repo.update(overrides)
    return repo


def star_times(recent: int, old: int = 0) -> list[datetime]:
    """집계 기간 안에 고르게 퍼진 recent 개 + 기간 이전 old 개의 스타 시각."""
    window = NOW - SINCE
    stamps = [NOW - window * (k + 0.5) / max(recent, 1) for k in range(recent)]
    return stamps + [SINCE - timedelta(hours=k + 1) for k in range(old)]


def fake_star_fetch(stars: dict[str, list[datetime]], fail=(), forbidden=False):
    """REST /repos/{name}/stargazers 를 흉내 냅니다(오래된 순, 100개씩, starred_at 포함).

    fail 에 든 저장소는 422, forbidden=True 면 모든 저장소가 403(Actions 의 GITHUB_TOKEN 과 같은 응답)입니다.
    """
    calls: list[tuple[str, int]] = []

    def fetch(path, params=None, token="", *, accept=None, raw=False, retries=3):
        match = re.fullmatch(r"/repos/(.+)/stargazers", path)
        if not match:
            raise AssertionError(f"예상하지 못한 API 경로: {path}")
        name, page = match.group(1), params["page"]
        calls.append((name, page))
        if accept != wa.STAR_MEDIA_TYPE:
            raise AssertionError("starred_at 을 받으려면 star+json 형식이 필요합니다")
        if forbidden:
            raise wa.GitHubAPIError(f"GitHub API 오류 403: {path} — Resource not accessible by integration", status=403)
        if name in fail:
            raise wa.GitHubAPIError("GitHub API 오류 422: pagination is limited", status=422)
        stamps = sorted(stars.get(name, []))
        return [{"starred_at": s.strftime("%Y-%m-%dT%H:%M:%SZ"), "user": {"login": "u"}}
                for s in stamps[(page - 1) * 100: page * 100]]

    fetch.calls = calls
    return fetch


SAMPLE_README = """<p align="center"><img src="logo.png"></p>

# Agent

[![CI](https://img.shields.io/badge/ci-passing-green)](https://example.com)

> Agent is an open-source coding agent that plans, edits files and runs tests in your terminal.

## Install

```bash
pip install agent
```

- feature one
"""

KOREAN_39 = ("Tool은 YAML 파일로 정의한 작업을 재현 가능한 개발 워크플로로 바꿔 주는 빠른 태스크 러너입니다. "
             "의존성 캐시와 병렬 실행을 기본으로 지원해 반복 작업을 크게 줄여 줍니다. "
             "로컬과 CI에서 같은 명령을 그대로 쓰고 싶은 개발자와 소규모 팀에게 특히 유용하며 설정도 간단합니다.")


def make_entry(rank: int, **overrides) -> wa.Entry:
    fields = dict(
        rank=rank, name=f"agent-{rank}", full_name=f"owner{rank}/agent-{rank}",
        url=f"https://github.com/owner{rank}/agent-{rank}",
        intro=wa.template_intro(make_repo(rank), 1000 - rank, "", SINCE), intro_source="template",
        weekly_stars=1000 - rank, stars=9000, language="Python",
        created_at=NOW - timedelta(days=60), topics=["ai-agents"], homepage="",
    )
    fields.update(overrides)
    return wa.Entry(**fields)


def fake_anthropic_module() -> types.ModuleType:
    """anthropic SDK 의 예외 계층만 흉내 낸 가짜 모듈(테스트 환경에 SDK 가 없어도 동작)."""
    module = types.ModuleType("anthropic")

    class APIError(Exception):
        def __init__(self, message="error"):
            super().__init__(message)
            self.message = message

    class APIStatusError(APIError):
        status_code = 500

    class APIConnectionError(APIError):
        pass

    class BadRequestError(APIStatusError):
        status_code = 400

    class AuthenticationError(APIStatusError):
        status_code = 401

    class PermissionDeniedError(APIStatusError):
        status_code = 403

    class NotFoundError(APIStatusError):
        status_code = 404

    class RateLimitError(APIStatusError):
        status_code = 429

    for cls in (APIError, APIStatusError, APIConnectionError, BadRequestError, AuthenticationError,
                PermissionDeniedError, NotFoundError, RateLimitError):
        setattr(module, cls.__name__, cls)
    module.Anthropic = mock.Mock(side_effect=AssertionError("테스트에서는 client 를 주입해야 합니다"))
    return module


class FakeClaudeClient:
    def __init__(self, *responses):
        self.calls: list[dict] = []
        self._responses = list(responses)
        self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def claude_response(text: str, stop_reason: str = "end_turn"):
    return types.SimpleNamespace(
        stop_reason=stop_reason,
        content=[types.SimpleNamespace(type="thinking", thinking=""),
                 types.SimpleNamespace(type="text", text=text)],
    )


class WordCountTests(unittest.TestCase):
    def test_english_and_korean(self):
        self.assertEqual(wa.count_words("This is a simple test."), 5)
        self.assertEqual(wa.count_words("한국어 문장은 띄어쓰기 기준으로 셉니다."), 5)

    def test_symbols_are_not_words(self):
        self.assertEqual(wa.count_words("Hello — world ★ · !"), 2)

    def test_cjk_without_spaces_counts_two_chars_per_word(self):
        self.assertEqual(wa.count_words("支持多种工具调用"), 4)

    def test_truncate(self):
        cut = wa.truncate_words(" ".join(f"word{i}" for i in range(80)), 20)
        self.assertLessEqual(wa.count_words(cut), 20)
        self.assertTrue(cut.endswith("…"))
        self.assertEqual(wa.truncate_words("short text", 10), "short text")

    def test_sample_korean_summary_is_in_range(self):
        self.assertEqual(wa.count_words(KOREAN_39), 39)


class ClassificationTests(unittest.TestCase):
    def test_agent_topics(self):
        self.assertTrue(wa.is_ai_agent(make_repo(1, topics=["agentic-ai"], description="Tooling")))

    def test_generic_agents_topic_needs_an_ai_signal(self):
        self.assertTrue(wa.is_ai_agent(make_repo(1, topics=["agents", "llm"], description="Framework")))
        self.assertFalse(wa.is_ai_agent(make_repo(2, name="node-agent", topics=["agents", "monitoring"],
                                                  description="Infrastructure monitoring agent for servers")))

    def test_text_signal_without_topics(self):
        self.assertTrue(wa.is_ai_agent(make_repo(1, topics=[], name="devbot",
                                                 description="An autonomous coding agent that fixes GitHub issues")))
        self.assertFalse(wa.is_ai_agent(make_repo(2, topics=[], name="ua-parser",
                                                  description="Fast user agent string parser")))

    def test_courses_and_lists_are_excluded(self):
        cfg = wa.Config()
        self.assertEqual(wa.exclusion_reason(make_repo(1, name="ai-agents-for-beginners",
                                                       description="12 Lessons to Get Started Building AI Agents"),
                                             cfg), "강좌·목록·자료 모음")
        self.assertEqual(wa.exclusion_reason(make_repo(2, name="awesome-ai-agents"), cfg), "강좌·목록·자료 모음")
        self.assertIsNone(wa.exclusion_reason(make_repo(3, description="An awesome AI agent for your terminal"), cfg))

    def test_basic_exclusions(self):
        cfg = wa.Config(exclude_keywords=("crypto",))
        self.assertEqual(wa.exclusion_reason(make_repo(1, fork=True), cfg), "포크")
        self.assertEqual(wa.exclusion_reason(make_repo(2, archived=True), cfg), "보관/비활성")
        self.assertEqual(wa.exclusion_reason(make_repo(3, language=None), cfg), "코드 언어 미검출")
        self.assertEqual(wa.exclusion_reason(make_repo(4, topics=["database"], name="fastdb",
                                                       description="A fast embedded database"), cfg), "AI 에이전트 아님")
        self.assertEqual(wa.exclusion_reason(make_repo(5, description="AI agent for crypto trading"), cfg),
                         "제외 키워드(crypto)")

    def test_filter_keeps_every_agent_sorted_by_total_stars(self):
        repos = [make_repo(5), make_repo(1), make_repo(3, fork=True), make_repo(2)]
        repos += [make_repo(100 + i, stargazers_count=60) for i in range(600)]  # 작은 저장소도 모두 남아야 다음 주 비교 가능
        with quiet():
            kept = wa.filter_candidates(repos, wa.Config())
        self.assertEqual([r["full_name"] for r in kept[:3]], ["owner1/agent-1", "owner2/agent-2", "owner5/agent-5"])
        self.assertEqual(len(kept), 603)


class SearchTests(unittest.TestCase):
    def test_search_merges_queries_and_paces_requests(self):
        queries: list[str] = []

        def fetch(path, params=None, token="", **kwargs):
            queries.append(params["q"])
            n = len(queries)
            return {"items": [make_repo(n), make_repo(n + 1)]}

        sleeps: list[float] = []
        with quiet():
            repos = wa.search_candidates(SINCE, NOW, wa.Config(github_token="t", min_stars=50),
                                         fetch=fetch, sleep=sleeps.append)
        self.assertEqual(len(queries), len(wa.CANDIDATE_QUERIES))
        self.assertEqual(len(repos), len(wa.CANDIDATE_QUERIES) + 1)  # 겹치는 결과는 한 번만
        self.assertTrue(all(q.endswith("stars:>=50 archived:false is:public") for q in queries))
        self.assertIn("pushed:>=2026-11-23", queries[0])
        self.assertIn("created:>=2026-11-01", queries[-1])
        self.assertEqual(sleeps, [2.2] * (len(wa.CANDIDATE_QUERIES) - 1))


class RecentStarTests(unittest.TestCase):
    def test_reads_last_pages_backwards_until_the_window_starts(self):
        fetch = fake_star_fetch({"a/one": star_times(30, 50), "b/two": star_times(250, 10)})
        one = wa.count_recent_stars("a/one", 80, SINCE, NOW, "t", fetch)
        two = wa.count_recent_stars("b/two", 260, SINCE, NOW, "t", fetch)
        self.assertEqual((one.weekly, two.weekly), (30, 250))
        self.assertEqual(fetch.calls, [("a/one", 1), ("b/two", 3), ("b/two", 2), ("b/two", 1)])

    def test_steps_back_when_the_search_total_is_stale(self):
        fetch = fake_star_fetch({"c/three": star_times(20, 60)})          # 실제 스타 80개
        count = wa.count_recent_stars("c/three", 120, SINCE, NOW, "t", fetch)  # 검색 결과는 120개
        self.assertEqual(count.weekly, 20)
        self.assertEqual(fetch.calls, [("c/three", 2), ("c/three", 1)])

    def test_caps_pages_and_extrapolates(self):
        fetch = fake_star_fetch({"big/repo": star_times(500)})
        count = wa.count_recent_stars("big/repo", 500, SINCE, NOW, "t", fetch, max_pages=2)
        self.assertTrue(count.estimated)
        self.assertAlmostEqual(count.weekly, 500, delta=10)
        self.assertEqual(len(fetch.calls), 2)


class WeeklyStarTests(unittest.TestCase):
    def count(self, repos, snapshot=None, stars=None, token="t", keep=wa.RANK_BUFFER, fail=(), forbidden=False,
              max_lookups=wa.DEFAULT_MAX_STAR_LOOKUPS):
        fetch = fake_star_fetch(stars or {}, fail=fail, forbidden=forbidden)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            counts = wa.count_weekly_stars(repos, SINCE, NOW, token, snapshot, fetch, keep=keep,
                                           max_lookups=max_lookups)
        self.warnings = err.getvalue()
        return counts, fetch

    def test_picks_new_snapshot_or_stargazers_and_skips_huge_repos(self):
        repos = [
            make_repo(1, stargazers_count=300, created_at="2026-11-28T00:00:00Z"),  # 이번 주 신규
            make_repo(2, stargazers_count=1_000),                                  # 7일 전 기록 900
            make_repo(3, stargazers_count=80),                                     # 기록 없음 → 스타 목록
            make_repo(4, stargazers_count=50_000),                                 # 기록 없음 + 4만 초과
        ]
        counts, fetch = self.count(repos, {"owner2/agent-2": (900, NOW - timedelta(days=7))},
                                   {"owner3/agent-3": star_times(30, 50)})
        self.assertEqual((counts["owner1/agent-1"].weekly, counts["owner1/agent-1"].method), (300, "new"))
        self.assertEqual((counts["owner2/agent-2"].weekly, counts["owner2/agent-2"].method), (100, "snapshot"))
        self.assertFalse(counts["owner2/agent-2"].estimated)
        self.assertEqual((counts["owner3/agent-3"].weekly, counts["owner3/agent-3"].method), (30, "stargazers"))
        self.assertEqual(counts["owner4/agent-4"].method, "too_big")
        self.assertFalse(counts["owner4/agent-4"].found)
        self.assertEqual(fetch.calls, [("owner3/agent-3", 1)])

    def test_big_repo_uses_a_short_snapshot_scaled_to_seven_days(self):
        counts, fetch = self.count([make_repo(4, stargazers_count=50_000)],
                                   {"owner4/agent-4": (49_900, NOW - timedelta(hours=18))})
        count = counts["owner4/agent-4"]
        self.assertEqual((count.method, count.weekly), ("snapshot", 933))  # 18시간에 +100 → 7일 환산
        self.assertTrue(count.estimated)
        self.assertEqual(fetch.calls, [])

    def test_snapshot_ages_outside_12h_to_14d_are_ignored(self):
        stars = {"owner3/agent-3": star_times(30, 50)}
        for age in (timedelta(hours=6), timedelta(days=20)):
            with self.subTest(age=age):
                counts, _ = self.count([make_repo(3, stargazers_count=80)], {"owner3/agent-3": (0, NOW - age)}, stars)
                self.assertEqual((counts["owner3/agent-3"].method, counts["owner3/agent-3"].weekly), ("stargazers", 30))

    def test_snapshot_is_rescaled_to_seven_days(self):
        counts, _ = self.count([make_repo(2, stargazers_count=1_000)],
                               {"owner2/agent-2": (900, NOW - timedelta(days=10))})
        self.assertEqual(counts["owner2/agent-2"].weekly, 70)
        self.assertTrue(counts["owner2/agent-2"].estimated)

    def test_without_token_stargazers_are_not_requested(self):
        counts, fetch = self.count([make_repo(3, stargazers_count=80)], token="")
        self.assertEqual(counts["owner3/agent-3"].method, "no_token")
        self.assertEqual(fetch.calls, [])
        self.assertIn("GITHUB_TOKEN", wa.build_caveat(counts))

    def test_skips_repos_that_cannot_reach_the_top(self):
        repos = [make_repo(1, stargazers_count=1000), make_repo(2, stargazers_count=900),
                 make_repo(3, stargazers_count=100)]
        stars = {"owner1/agent-1": star_times(500, 500), "owner2/agent-2": star_times(400, 500),
                 "owner3/agent-3": star_times(50, 50)}
        counts, fetch = self.count(repos, stars=stars, keep=2)
        self.assertEqual((counts["owner1/agent-1"].weekly, counts["owner2/agent-2"].weekly), (500, 400))
        self.assertNotIn("owner3/agent-3", counts)  # 누적 100 ≤ 2위의 주간 스타 400 → 조회 생략
        self.assertNotIn("owner3/agent-3", {name for name, _ in fetch.calls})

    def test_api_error_marks_repo_not_found(self):
        counts, _ = self.count([make_repo(5, stargazers_count=200)], fail={"owner5/agent-5"})
        self.assertFalse(counts["owner5/agent-5"].found)

    def test_forbidden_star_list_stops_lookups_after_the_first_403(self):
        repos = [make_repo(i, stargazers_count=1000 - i * 100) for i in range(1, 6)]  # 기록 없는 저장소 5곳
        repos.append(make_repo(9, stargazers_count=800))                                # 7일 전 기록 있음
        counts, fetch = self.count(repos, {"owner9/agent-9": (700, NOW - timedelta(days=7))}, forbidden=True)
        self.assertEqual(fetch.calls, [("owner1/agent-1", 9)])  # 첫 403 이후로는 묻지 않음
        self.assertEqual(self.warnings.count("[경고]"), 1)      # 경고도 한 번만
        self.assertEqual({counts[f"owner{i}/agent-{i}"].method for i in range(1, 6)}, {"no_access"})
        self.assertEqual((counts["owner9/agent-9"].method, counts["owner9/agent-9"].weekly), ("snapshot", 100))
        self.assertIn("지난 실행 기록이 없는 저장소 5곳", wa.build_caveat(counts))

    def test_star_list_lookups_stop_at_the_budget(self):
        repos = [make_repo(1, stargazers_count=300), make_repo(2, stargazers_count=200)]
        stars = {"owner1/agent-1": star_times(30, 270), "owner2/agent-2": star_times(20, 180)}
        counts, fetch = self.count(repos, stars=stars, max_lookups=1)
        self.assertEqual((counts["owner1/agent-1"].method, counts["owner1/agent-1"].weekly), ("stargazers", 30))
        self.assertEqual(counts["owner2/agent-2"].method, "budget")
        self.assertEqual({name for name, _ in fetch.calls}, {"owner1/agent-1"})

    def test_rank_orders_by_weekly_then_total_and_drops_zero(self):
        repos = [make_repo(1), make_repo(2), make_repo(3), make_repo(4)]
        counts = {
            "owner1/agent-1": wa.StarCount(weekly=100, total=500),
            "owner2/agent-2": wa.StarCount(weekly=300, total=400),
            "owner3/agent-3": wa.StarCount(weekly=100, total=900),
            "owner4/agent-4": wa.StarCount(weekly=0, total=1000),
        }
        ranked = wa.rank_by_weekly_stars(repos, counts)
        self.assertEqual([repo["full_name"] for repo, _ in ranked],
                         ["owner2/agent-2", "owner3/agent-3", "owner1/agent-1"])

    def test_caveat_mentions_excluded_and_estimated_counts(self):
        counts = {"a/x": wa.StarCount(total=50_000, method="too_big", found=False),
                  "a/w": wa.StarCount(total=900, method="no_access", found=False),
                  "a/v": wa.StarCount(total=80, method="no_access", found=False),  # 10위(주간 100)보다 작아 순위와 무관
                  "b/y": wa.StarCount(weekly=5, method="snapshot", estimated=True)}
        caveat = wa.build_caveat(counts, min_weekly=100)
        self.assertIn("지난 실행 기록이 없는 저장소 2곳", caveat)
        self.assertIn("'추정' 표시", caveat)
        self.assertEqual(wa.build_caveat({"c/z": wa.StarCount(weekly=1, method="new")}), "")

    def test_snapshot_save_merges_and_expires_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data" / "star-snapshot.json"
            previous = {"old/gone": (5, NOW - timedelta(days=40)), "kept/away": (7, NOW - timedelta(days=10)),
                        "a/one": (1, NOW - timedelta(days=7)), "c/fresh": (4, NOW - timedelta(hours=9))}
            saved = wa.save_snapshot(path, previous, NOW, {"a/one": 3, "b/two": 2, "c/fresh": 9})
            expected = {"kept/away": (7, NOW - timedelta(days=10)), "a/one": (3, NOW), "b/two": (2, NOW),
                        "c/fresh": (4, NOW - timedelta(hours=9))}  # 6일이 안 된 기록은 재실행해도 그대로 유지
            self.assertEqual(saved, expected)
            self.assertEqual(wa.load_snapshot(path), expected)
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(wa.load_snapshot(path), {})
            self.assertEqual(wa.load_snapshot(Path(tmp) / "missing.json"), {})


class TemplateIntroTests(unittest.TestCase):
    CASES = {
        "normal": (make_repo(1), 1234, SAMPLE_README, False),
        "new_repo": (make_repo(2, created_at="2026-11-28T10:00:00Z"), 4321, "", False),
        "estimated": (make_repo(3), 12000, "", True),
        "long_description": (make_repo(4, description=" ".join(["very"] * 90)), 99, "", False),
        "no_description_with_readme": (make_repo(5, description=None), 10, SAMPLE_README, False),
        "no_description_no_readme": (make_repo(6, description="", topics=[], license=None), 5, "", False),
        "chinese": (make_repo(7, description="一个基于大模型的智能体框架，支持多种工具调用与长期记忆，开箱即用" * 3), 777, "", False),
        "noisy": (make_repo(8, description='Try https://example.com :rocket: **Fast** `cli` "quoted" agent'), 64, "", False),
        "no_language": (make_repo(9, language=None, topics=[], license={"spdx_id": "NOASSERTION"}), 50, "", False),
        "huge": (make_repo(10, stargazers_count=1234567), 98765, "", False),
    }

    def test_every_case_is_30_to_50_words(self):
        for label, (repo, weekly, readme_md, estimated) in self.CASES.items():
            with self.subTest(label):
                intro = wa.template_intro(repo, weekly, wa.readme_to_text(readme_md), SINCE, estimated)
                words = wa.count_words(intro)
                self.assertGreaterEqual(words, wa.MIN_WORDS, intro)
                self.assertLessEqual(words, wa.MAX_WORDS, intro)
                self.assertNotIn("http", intro)
                self.assertNotIn('""', intro)

    def test_mentions_weekly_and_total_stars(self):
        intro = wa.template_intro(make_repo(1), 1234, "", SINCE)
        self.assertIn("스타 1,234개를 새로 받아 누적 4,990개", intro)

    def test_new_repo_and_estimate_wording(self):
        new = wa.template_intro(make_repo(2, created_at="2026-11-28T10:00:00Z"), 10, "", SINCE)
        self.assertIn("11월 28일 GitHub에 처음 공개", new)
        self.assertIn("약 12,000개", wa.template_intro(make_repo(3), 12000, "", SINCE, estimated=True))

    def test_uses_readme_when_description_is_missing(self):
        intro = wa.template_intro(make_repo(5, description=None), 10, wa.readme_to_text(SAMPLE_README), SINCE)
        self.assertIn("open-source coding agent", intro)


class SelectionTests(unittest.TestCase):
    def test_selects_ten_in_weekly_order_with_owner_cap(self):
        repos = [make_repo(i) for i in range(1, 15)] + [
            make_repo(20, owner="bigcorp", name="a"), make_repo(21, owner="bigcorp", name="b"),
            make_repo(22, owner="bigcorp", name="c"), make_repo(23, description=""),
        ]
        counts = {r["full_name"]: wa.StarCount(weekly=100 + i, total=10_000) for i, r in enumerate(repos)}
        counts["bigcorp/a"].weekly, counts["bigcorp/b"].weekly, counts["bigcorp/c"].weekly = 900, 800, 700
        counts["owner23/agent-23"].weekly = 600   # 설명도 README 도 없음 → 제외
        readmes = {r["full_name"]: SAMPLE_README for r in repos}
        readmes["owner23/agent-23"] = ""
        with quiet():
            entries = wa.select_entries(wa.rank_by_weekly_stars(repos, counts), wa.Config(max_per_owner=2),
                                        SINCE, lambda name: readmes[name])
        names = [e.full_name for e in entries]
        self.assertEqual(len(entries), wa.TOP_N)
        self.assertEqual(names[:2], ["bigcorp/a", "bigcorp/b"])
        self.assertNotIn("bigcorp/c", names)
        self.assertNotIn("owner23/agent-23", names)
        self.assertEqual([e.weekly_stars for e in entries], sorted((e.weekly_stars for e in entries), reverse=True))
        self.assertTrue(all(e.stars == 10_000 for e in entries))
        wa.validate_entries(entries)


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.entries = [make_entry(i) for i in range(1, 11)]

    def test_valid_digest_passes(self):
        wa.validate_entries(self.entries)

    def test_nine_entries_fail(self):
        with self.assertRaises(wa.DigestError):
            wa.validate_entries(self.entries[:9])

    def test_short_or_long_intro_fails(self):
        for intro in ("너무 짧은 소개입니다.", " ".join(["단어"] * 51)):
            with self.subTest(intro[:10]):
                entries = [make_entry(i) for i in range(1, 11)]
                entries[3].intro = intro
                with self.assertRaises(wa.DigestError):
                    wa.validate_entries(entries)

    def test_missing_link_fails(self):
        self.entries[5].url = ""
        with self.assertRaises(wa.DigestError):
            wa.validate_entries(self.entries)

    def test_zero_weekly_stars_fails(self):
        self.entries[2].weekly_stars = 0
        with self.assertRaises(wa.DigestError):
            wa.validate_entries(self.entries)

    def test_duplicate_repository_fails(self):
        self.entries[9] = make_entry(10, full_name=self.entries[0].full_name)
        with self.assertRaises(wa.DigestError):
            wa.validate_entries(self.entries)


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.entries = [make_entry(i) for i in range(1, 11)]
        self.entries[0].name = "evil_<script>*tool*"
        self.entries[0].intro = wa.template_intro(
            make_repo(1, description="Uses <script>alert(1)</script> and *stars* | pipes"), 999, "", SINCE)
        self.entries[1].homepage = "https://example.com/docs"
        self.entries[2].is_new = True
        self.entries[3].estimated = True

    def test_markdown_has_ten_items_with_links_and_escapes_input(self):
        md = wa.render_markdown(self.entries, SINCE, NOW, NOW, "테스트", "대형 저장소 1곳 제외")
        wa.validate_markdown(md)
        self.assertEqual(len(re.findall(r"^## \d+\. ", md, flags=re.M)), 10)
        self.assertEqual(len(re.findall(r"^- 공식 링크: <https://github\.com/", md, flags=re.M)), 10)
        self.assertIn("- 홈페이지: <https://example.com/docs>", md)
        self.assertIn("2026-11-25(수) 03:00 ~ 2026-12-02(수) 03:00 (KST)", md)
        self.assertIn("- **참고:** 대형 저장소 1곳 제외", md)
        self.assertIn("이번 주 ★ +999", md)
        self.assertIn("신규 공개", md)
        self.assertIn("(추정)", md)
        self.assertNotIn("<script>", md)
        self.assertIn("evil\\_\\<script\\>\\*tool\\*", md)

    def test_html_escapes_user_text(self):
        page = wa.render_html(self.entries, SINCE, NOW, NOW, "테스트")
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertEqual(page.count("공식 링크:"), 10)
        self.assertNotIn("참고:", page)

    def test_subject(self):
        self.assertEqual(wa.build_subject(NOW), "[GitHub AI 에이전트 주간 트렌드] 2026-12-02 인기 AI 에이전트 TOP 10")


class ClaudeSummarizerTests(unittest.TestCase):
    def setUp(self):
        self.fake = fake_anthropic_module()
        patcher = mock.patch.dict(sys.modules, {"anthropic": self.fake})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = make_repo(1)

    def make(self, *responses):
        client = FakeClaudeClient(*responses)
        return wa.ClaudeSummarizer("test-key", client=client), client

    def test_valid_summary_is_used_and_request_is_well_formed(self):
        summarizer, client = self.make(claude_response(KOREAN_39))
        self.assertEqual(summarizer.summarize(self.repo, "readme text", 1234), KOREAN_39)
        call = client.calls[0]
        self.assertEqual(call["model"], "claude-opus-5-5")
        self.assertEqual(call["fallbacks"], "default")
        self.assertIn("server-side-fallback-2026-07-01", call["betas"])
        self.assertEqual(call["output_config"], {"effort": "medium"})
        self.assertIn("지난 7일 동안 받은 스타: 1,234", call["messages"][0]["content"])
        self.assertIn("readme text", call["messages"][0]["content"])

    def test_retries_once_when_length_is_off(self):
        summarizer, client = self.make(claude_response("짧은 소개입니다."), claude_response(KOREAN_39))
        with quiet():
            self.assertEqual(summarizer.summarize(self.repo, "", 10), KOREAN_39)
        self.assertEqual(len(client.calls), 2)
        self.assertIn("직전 시도", client.calls[1]["messages"][0]["content"])

    def test_refusal_and_auth_error_fall_back_to_template(self):
        summarizer, _ = self.make(claude_response("", stop_reason="refusal"))
        with quiet():
            self.assertIsNone(summarizer.summarize(self.repo, "", 10))
        summarizer, client = self.make(self.fake.AuthenticationError("invalid x-api-key"))
        with quiet():
            self.assertIsNone(summarizer.summarize(self.repo, "", 10))
            self.assertIsNone(summarizer.summarize(make_repo(2), "", 10))
        self.assertFalse(summarizer.enabled)
        self.assertEqual(len(client.calls), 1)

    def test_strips_urls_and_wrapping_quotes(self):
        summarizer, _ = self.make(claude_response(f'"{KOREAN_39} https://example.com"'))
        self.assertEqual(summarizer.summarize(self.repo, "", 10), KOREAN_39)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.repos = [make_repo(i, stargazers_count=i * 3 + 5) for i in range(1, 31)] + [
            make_repo(50, topics=["database"], name="fastdb", description="A fast embedded database"),
            make_repo(99, stargazers_count=50_000),
        ]
        self.star_fetch = fake_star_fetch({f"owner{i}/agent-{i}": star_times(i * 3, 5) for i in range(1, 31)})

    def fetch(self, path, params=None, token="", *, accept=None, raw=False, retries=3):
        if path == "/search/repositories":
            return {"items": self.repos}
        if path.endswith("/readme"):
            return SAMPLE_README
        return self.star_fetch(path, params, token, accept=accept, raw=raw, retries=retries)

    def run_pipeline(self, tmp, dry_run=False, previous=None, previous_age=timedelta(days=7)):
        snapshot_path = Path(tmp) / "data" / "star-snapshot.json"
        if previous is not None:
            wa.save_snapshot(snapshot_path, {}, NOW - previous_age, previous)
        sent = []
        cfg = wa.Config(github_token="t", mail_from="sender@example.com", mail_to=["team@example.com"],
                        smtp_password="x", output_dir=Path(tmp), snapshot_path=snapshot_path, dry_run=dry_run)
        with quiet():
            md_path = wa.run(cfg, now=NOW, fetch=self.fetch, sender=lambda *args: sent.append(args),
                             sleep=lambda seconds: None)
        return md_path, sent, snapshot_path

    def test_first_run_ranks_by_weekly_stars_and_saves_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            md_path, sent, snapshot_path = self.run_pipeline(tmp)
            self.assertEqual(md_path.name, "2026-12-02.md")
            self.assertTrue((Path(tmp) / "2026-12-02.html").exists())
            saved = wa.load_snapshot(snapshot_path)
        self.assertEqual(len(sent), 1)
        _, subject, text_body, html_body = sent[0]
        self.assertIn("TOP 10", subject)
        self.assertEqual(re.findall(r"^## \d+\. (\S+)", text_body, flags=re.M),
                         [f"agent-{i}" for i in range(30, 20, -1)])  # 주간 스타 90, 87, … 순
        self.assertIn("이번 주 ★ +90", text_body)
        self.assertIn("지난 실행 기록이 없는 저장소 1곳", text_body)  # 4만 개가 넘는 agent-99
        self.assertNotIn("fastdb", text_body)
        self.assertEqual(html_body.count("공식 링크:"), 10)
        self.assertEqual(len(saved), 31)
        self.assertEqual(saved["owner99/agent-99"], (50_000, NOW))

    def test_next_run_ranks_big_repos_through_the_snapshot(self):
        previous = {f"owner{i}/agent-{i}": 5 for i in range(1, 31)}   # 7일 전 누적 스타 5개
        previous["owner99/agent-99"] = 49_000                         # 7일 동안 +1,000
        with tempfile.TemporaryDirectory() as tmp:
            _, sent, _ = self.run_pipeline(tmp, previous=previous)
        text_body = sent[0][2]
        headings = re.findall(r"^## \d+\. (\S+)", text_body, flags=re.M)
        self.assertEqual(headings[:3], ["agent-99", "agent-30", "agent-29"])
        self.assertIn("이번 주 ★ +1,000", text_body)
        self.assertNotIn("지난 실행 기록이 없는", text_body)
        self.assertEqual(self.star_fetch.calls, [])  # 모두 지난 기록과 비교 → 스타 목록 조회 없음

    def test_actions_token_ranks_through_the_snapshot_without_star_lists(self):
        self.star_fetch = fake_star_fetch({}, forbidden=True)  # GitHub Actions 기본 토큰: 스타 목록 403
        previous = {f"owner{i}/agent-{i}": 5 for i in range(1, 31)}
        previous["owner99/agent-99"] = 49_000
        with tempfile.TemporaryDirectory() as tmp:
            _, sent, _ = self.run_pipeline(tmp, previous=previous)
        headings = re.findall(r"^## \d+\. (\S+)", sent[0][2], flags=re.M)
        self.assertEqual(headings[:3], ["agent-99", "agent-30", "agent-29"])
        self.assertEqual(self.star_fetch.calls, [])

    def test_first_run_without_star_access_only_saves_the_baseline(self):
        self.star_fetch = fake_star_fetch({}, forbidden=True)
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
                md_path, sent, snapshot_path = self.run_pipeline(tmp)
            saved = wa.load_snapshot(snapshot_path)
            notice = summary.read_text(encoding="utf-8")
            reports = sorted(p.name for p in Path(tmp).glob("*.md") if p.name != "summary.md")
        self.assertIsNone(md_path)        # 실패(DigestError)가 아니라 정상 종료
        self.assertEqual(sent, [])        # 메일은 보내지 않음
        self.assertEqual(reports, [])
        self.assertEqual(len(saved), 31)  # 다음 실행의 비교 기준은 저장
        self.assertEqual(len(self.star_fetch.calls), 1)
        self.assertIn("스타 기록만 저장했습니다", notice)
        self.assertIn("2026-12-02(수) 15:00(KST) 이후 실행부터", notice)

    def test_rerun_within_12_hours_keeps_the_earlier_baseline(self):
        self.star_fetch = fake_star_fetch({}, forbidden=True)
        previous = {f"owner{i}/agent-{i}": 5 for i in range(1, 31)}
        with tempfile.TemporaryDirectory() as tmp:
            md_path, sent, snapshot_path = self.run_pipeline(tmp, previous=previous, previous_age=timedelta(hours=2))
            saved = wa.load_snapshot(snapshot_path)
        self.assertIsNone(md_path)
        self.assertEqual(sent, [])
        self.assertEqual(saved["owner1/agent-1"], (5, NOW - timedelta(hours=2)))  # 기준 시각을 앞당기지 않음
        self.assertEqual(saved["owner99/agent-99"], (50_000, NOW))                # 새 후보는 추가

    def test_dry_run_before_the_baseline_matures_says_when_mail_starts(self):
        self.star_fetch = fake_star_fetch({}, forbidden=True)
        previous = {f"owner{i}/agent-{i}": 5 for i in range(1, 31)}
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
                md_path, sent, snapshot_path = self.run_pipeline(tmp, dry_run=True, previous=previous,
                                                                 previous_age=timedelta(hours=2))
            saved = wa.load_snapshot(snapshot_path)
            notice = summary.read_text(encoding="utf-8")
        self.assertIsNone(md_path)
        self.assertEqual(sent, [])
        self.assertNotIn("owner99/agent-99", saved)  # dry run 은 기록을 바꾸지 않음
        self.assertIn("[DRY RUN]", notice)
        self.assertIn("2026-12-02(수) 13:00(KST) 이후 실행부터", notice)  # 2시간 전 기록 + 12시간

    def test_dry_run_does_not_send_or_save_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, sent, snapshot_path = self.run_pipeline(tmp, dry_run=True)
            self.assertFalse(snapshot_path.exists())
        self.assertEqual(sent, [])

    def test_snapshot_is_saved_even_when_validation_fails(self):
        self.repos = self.repos[:5]  # 지난 기록은 있지만 후보가 5곳뿐 → 10개를 못 채워 발송하지 않음
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(wa.DigestError):
                self.run_pipeline(tmp, previous={f"owner{i}/agent-{i}": 5 for i in range(1, 6)})
            saved = wa.load_snapshot(Path(tmp) / "data" / "star-snapshot.json")
        self.assertEqual(saved["owner1/agent-1"], (8, NOW))  # 7일 된 기록은 이번 값으로 갱신


class ConfigTests(unittest.TestCase):
    def test_from_env_parses_values_and_strips_app_password(self):
        env = {"GITHUB_TOKEN": "ghp_test", "MAIL_FROM": "sender@example.com", "MAIL_TO": "a@example.com, b@example.com",
               "SMTP_PASSWORD": "abcd efgh ijkl mnop", "ANTHROPIC_API_KEY": "", "MIN_STARS": "100",
               "MAX_STAR_LOOKUPS": "300", "EXCLUDE_KEYWORDS": "Crypto, VPN"}
        with mock.patch.dict(os.environ, env, clear=True):
            cfg = wa.Config.from_env()
        self.assertEqual(cfg.mail_to, ["a@example.com", "b@example.com"])
        self.assertEqual(cfg.smtp_password, "abcdefghijklmnop")
        self.assertEqual((cfg.min_stars, cfg.max_star_lookups), (100, 300))
        self.assertEqual(cfg.exclude_keywords, ("crypto", "vpn"))
        cfg.check()

    def test_dry_run_skips_mail_checks(self):
        wa.Config(dry_run=True).check()

    def test_check_reports_missing_mail_secrets(self):
        with self.assertRaises(wa.ConfigError) as ctx:
            wa.Config().check()
        self.assertIn("MAIL_FROM", str(ctx.exception))

    def test_load_dotenv_does_not_override_existing_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("# comment\nMAIL_TO=\"x@example.com\"\nexport SMTP_HOST=smtp.example.com\n"
                            "MAIL_FROM=file@example.com\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"MAIL_FROM": "env@example.com"}, clear=True):
                wa.load_dotenv(path)
                self.assertEqual(os.environ["MAIL_TO"], "x@example.com")
                self.assertEqual(os.environ["SMTP_HOST"], "smtp.example.com")
                self.assertEqual(os.environ["MAIL_FROM"], "env@example.com")


class EmailTests(unittest.TestCase):
    def test_send_email_builds_text_and_html_parts(self):
        cfg = wa.Config(mail_from="sender@example.com", mail_to=["a@example.com", "b@example.com"],
                        smtp_password="secretpw")
        with mock.patch.object(wa.smtplib, "SMTP_SSL") as smtp_cls:
            wa.send_email(cfg, "제목", "# 본문", "<p>본문</p>")
        server = smtp_cls.return_value
        server.login.assert_called_once_with("sender@example.com", "secretpw")
        msg = server.send_message.call_args.args[0]
        self.assertEqual(msg["To"], "a@example.com, b@example.com")
        self.assertEqual(msg["Subject"], "제목")
        self.assertIn("# 본문", msg.get_body(("plain",)).get_content())
        self.assertIn("<p>본문</p>", msg.get_body(("html",)).get_content())


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / ".github" / "workflows" / "weekly-ai-agents.yml").read_text(encoding="utf-8")

    def test_runs_every_wednesday_at_3am_kst(self):
        self.assertRegex(self.text, r"(?m)^\s*- cron: '0 3 \* \* 3'")
        self.assertRegex(self.text, r"(?m)^\s*timezone: 'Asia/Seoul'")

    def test_email_footer_label_matches_cron(self):
        _, hour, _, _, weekday = re.search(r"cron: '([^']+)'", self.text).group(1).split()
        self.assertIn(f"{'일월화수목금토'[int(weekday)]}요일", wa.SCHEDULE_LABEL)
        self.assertIn(f"{int(hour) % 12 or 12}시", wa.SCHEDULE_LABEL)

    def test_manual_trigger_secrets_and_snapshot_commit(self):
        self.assertIn("workflow_dispatch:", self.text)
        self.assertIn("GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}", self.text)
        self.assertIn("!cancelled() && !inputs.dry_run", self.text)   # 발송이 실패해도 스타 기록은 커밋
        self.assertIn("for path in reports data", self.text)
        for secret in ("MAIL_FROM", "MAIL_TO", "GMAIL_APP_PASSWORD"):
            self.assertIn(f"secrets.{secret}", self.text)


if __name__ == "__main__":
    unittest.main()
