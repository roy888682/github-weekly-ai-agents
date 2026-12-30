"""weekly_ai_agents.py 단위 테스트 — 후보 모으기, 거르기, 별 세기와 워크플로 설정을 검증합니다.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from helpers import ROOT, quiet

import digest
import weekly_ai_agents as wa

NOW = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)  # = 2026-12-02(수) 03:00 KST
WEEK = timedelta(days=7)


def make_repo(i: int, **overrides) -> dict:
    owner = overrides.pop("owner", f"owner{i}")
    name = overrides.pop("name", f"agent-{i}")
    return {"full_name": f"{owner}/{name}", "name": name, "html_url": f"https://github.com/{owner}/{name}",
            "description": f"An autonomous AI agent number {i} that automates developer workflows with LLM tools.",
            "language": "Python", "stargazers_count": 5000 - i * 10, "topics": ["ai-agents", "llm"],
            "created_at": "2026-10-01T00:00:00Z", "homepage": "", "fork": False, "archived": False, "disabled": False,
            **overrides}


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

    def test_exclusions(self):
        cfg = wa.AgentConfig(exclude_keywords=("crypto",))
        cases = {
            "강좌·목록·자료 모음": [make_repo(1, description="12 Lessons to Get Started Building AI Agents"),
                             make_repo(2, name="awesome-ai-agents")],
            "포크": [make_repo(3, fork=True)],
            "보관/비활성": [make_repo(4, archived=True)],
            "코드 언어 미검출": [make_repo(5, language=None)],
            "AI 에이전트 아님": [make_repo(6, topics=["database"], name="fastdb", description="A fast embedded database")],
            "제외 키워드(crypto)": [make_repo(7, description="AI agent for crypto trading")],
        }
        for reason, repos in cases.items():
            for repo in repos:
                self.assertEqual(wa.exclusion_reason(repo, cfg), reason)
        self.assertIsNone(wa.exclusion_reason(make_repo(8, description="An awesome AI agent for your terminal"), cfg))


class SearchTests(unittest.TestCase):
    def test_search_merges_queries_and_paces_requests(self):
        queries: list[str] = []

        def fetch(path, params=None, token="", **kwargs):
            queries.append(params["q"])
            return {"items": [make_repo(len(queries)), make_repo(len(queries) + 1)]}

        sleeps: list[float] = []
        with quiet():
            repos = wa.search_candidates(NOW, wa.AgentConfig(github_token="t"), fetch=fetch, sleep=sleeps.append)
        self.assertEqual(len(queries), len(wa.CANDIDATE_QUERIES))
        self.assertEqual(len(repos), len(wa.CANDIDATE_QUERIES) + 1)  # 겹치는 결과는 한 번만
        self.assertTrue(all(q.endswith("stars:>=50 archived:false is:public") for q in queries))
        self.assertIn("pushed:>=2026-11-23", queries[0])
        self.assertIn("created:>=2026-11-01", queries[-1])
        self.assertEqual(sleeps, [2.2] * (len(wa.CANDIDATE_QUERIES) - 1))


class StarTests(unittest.TestCase):
    def gain(self, repo: dict, *records: tuple[timedelta, int]):
        return wa.weekly_gain(repo, [(NOW - age, {repo["full_name"]: stars}) for age, stars in records], NOW)

    def test_new_repository_counts_every_star(self):
        repo = make_repo(1, stargazers_count=300, created_at="2026-11-28T00:00:00Z")
        self.assertEqual(self.gain(repo), (300, False))

    def test_compares_with_the_record_closest_to_seven_days_ago(self):
        repo = make_repo(2, stargazers_count=1000)
        self.assertEqual(self.gain(repo, (timedelta(days=1), 990), (WEEK, 900), (timedelta(days=13), 100)), (100, False))

    def test_other_ages_are_scaled_to_seven_days_and_marked_as_rough(self):
        repo = make_repo(2, stargazers_count=1000)
        self.assertEqual(self.gain(repo, (timedelta(days=10), 900)), (70, True))
        self.assertEqual(self.gain(repo, (timedelta(days=3, hours=12), 900)), (200, True))
        self.assertEqual(self.gain(repo, (timedelta(days=7, hours=12), 850)), (140, False))    # 하루 이내 차이는 그대로 믿습니다

    def test_unknown_or_shrinking_repositories(self):
        self.assertIsNone(self.gain(make_repo(3)))
        self.assertEqual(self.gain(make_repo(3, stargazers_count=10), (WEEK, 50)), (0, False))

    def test_daily_records_are_kept_for_two_weeks(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "stars"
            for days in range(20, -1, -1):
                wa.save_record(folder, NOW - timedelta(days=days), [make_repo(1, stargazers_count=100 - days)])
            self.assertEqual([p.stem for p in sorted(folder.iterdir())][::14], ["2026-11-18", "2026-12-02"])
            wa.save_record(folder, NOW + timedelta(hours=5), [make_repo(1, stargazers_count=999)])  # 같은 날 두 번째 실행
            records = wa.load_records(folder, NOW + timedelta(hours=5))
            self.assertNotIn(999, [stars["owner1/agent-1"] for _, stars in records])
            self.assertEqual(max(at for at, _ in records), NOW - timedelta(days=1))                 # 12시간이 안 된 기록은 빼고
            self.assertEqual(wa.load_records(Path(tmp) / "없는 폴더", NOW), [])


class CollectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = wa.AgentConfig(github_token="t", data_dir=Path(folder.name))
        self.stars = Path(folder.name) / "stars"

    def collect(self, repos):
        with quiet():
            return wa.collect(self.cfg, NOW, lambda *args, **kwargs: {"items": repos}, sleep=lambda seconds: None)

    def test_ranks_by_stars_gained_this_week(self):
        wa.save_record(self.stars, NOW - WEEK, [make_repo(1, stargazers_count=40_000), make_repo(2, stargazers_count=100)])
        wa.save_record(self.stars, NOW - timedelta(days=4), [make_repo(3, stargazers_count=1000)])
        candidates, notes = self.collect([
            make_repo(1, stargazers_count=40_500), make_repo(2, stargazers_count=2100),
            make_repo(3, stargazers_count=1400),                                                   # 나흘 전 기록뿐 → 어림
            make_repo(4, stargazers_count=600, created_at="2026-11-27T16:00:00Z"),                 # 이번 주에 처음 공개
            make_repo(5, stargazers_count=90_000),                                                 # 기록 없음 → 내일부터
            make_repo(6, stargazers_count=9000, fork=True)])
        self.assertEqual([(c.repo["name"], c.score) for c in candidates],
                         [("agent-2", 2000), ("agent-3", 700), ("agent-4", 600), ("agent-1", 500)])
        self.assertEqual(candidates[0].meta, ["지난 7일 동안 받은 별(★) 2,000개", "지금까지 모두 2,100개"])
        self.assertEqual(candidates[1].meta[0], "지난 7일 동안 받은 별(★) 약 700개")
        self.assertEqual(candidates[2].meta[1], "11월 28일에 처음 공개")
        self.assertTrue((self.stars / "2026-12-02.json").exists())

        entry = lambda c: digest.Entry(1, "", c.repo["full_name"], "", c.score, c.meta, "")
        self.assertEqual(notes([entry(candidates[0])]), [])
        self.assertEqual(len(notes([entry(candidates[1])])), 1)

    def test_first_run_only_saves_the_star_counts(self):
        with self.assertRaises(digest.Postpone):
            self.collect([make_repo(1)])
        self.assertTrue((self.stars / "2026-12-02.json").exists())


class SettingTests(unittest.TestCase):
    def test_config_reads_min_stars(self):
        with mock.patch.dict(os.environ, {"MIN_STARS": "100", "GEMINI_API_KEY": "g"}, clear=True):
            cfg = wa.AgentConfig.from_env(dry_run=True)
        self.assertEqual((cfg.min_stars, cfg.gemini_api_key, cfg.dry_run), (100, "g", True))

    def test_subject(self):
        self.assertEqual(wa.PAGE.subject.format("2026-12-02"),
                         "[GitHub AI 에이전트 데일리 트렌드] 2026-12-02 인기 AI 에이전트 TOP 10")


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / ".github" / "workflows" / "weekly-ai-agents.yml").read_text(encoding="utf-8")

    def test_wakes_every_hour_and_starts_after_three(self):
        self.assertRegex(self.text, r"(?m)^\s*- cron: '\d+ \* \* \* \*'")
        self.assertRegex(self.text, r"START: '03:\d\d'")
        self.assertEqual(digest.SCHEDULE_LABEL, "매일 오전 3시(KST)")

    def test_report_and_star_counts_are_saved_before_the_mail_goes_out(self):
        self.assertLess(self.text.index("git push"), self.text.index("--send"))
        self.assertIn("for path in reports data", self.text)

    def test_triggers_and_secrets(self):
        for needed in ("workflow_dispatch:", "data/run-now.txt"):
            self.assertIn(needed, self.text)
        secrets = set(re.findall(r"secrets\.(\w+)", self.text))
        self.assertLessEqual({"GITHUB_TOKEN", "MAIL_FROM", "MAIL_TO", "GMAIL_APP_PASSWORD", "GEMINI_API_KEY"}, secrets)


if __name__ == "__main__":
    unittest.main()
