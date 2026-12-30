"""digest.py, github_api.py, gate.py 단위 테스트 — 가짜 GitHub, AI, SMTP 로 검증합니다 (두 메일러의 공통 파일)."""

from __future__ import annotations

import os
import re
import smtplib
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from helpers import FakeBackend, answer, quiet

import digest as dg
import gate
import github_api
from explain import Explanation, NoAnswer, OutOfService, Writer

NOW = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)  # = 2026-12-02(수) 03:00 KST (정기 발송 시각)
TODAY = date(2026, 12, 2)
PAGE = dg.Page(sender="시험 메일러", subject="[시험] {} TOP 10", title="오늘의 TOP 10", intro=["머리말이에요."])

SAMPLE_README = """<p align="center"><img src="logo.png"></p>

# Tool

[![CI](https://img.shields.io/badge/ci-passing-green)](https://example.com) [![PyPI](https://img.shields.io/pypi/v/tool)](https://pypi.org)

> Tool is a blazing fast task runner that turns plain YAML files into reproducible developer workflows.

## Install

```bash
pip install tool
```

- feature one: it remembers finished work so the next run takes only 12 seconds
- feature two: it runs many jobs at the same time and shows the progress on one screen
"""


def make_repo(i: int, **overrides) -> dict:
    owner = overrides.pop("owner", f"owner{i}")
    name = overrides.pop("name", f"tool-{i}")
    return {"full_name": f"{owner}/{name}", "name": name, "html_url": f"https://github.com/{owner}/{name}",
            "description": f"A fast command line tool number {i} that automates boring tasks.", "homepage": "", **overrides}


def make_candidates(count: int) -> list[dg.Candidate]:
    return [dg.Candidate(make_repo(i), 5000 - i * 10, [f"별(★) {5000 - i * 10:,}개"]) for i in range(count)]


def make_entry(rank: int, **overrides) -> dg.Entry:
    text = answer()
    del text["harmful"], text["caution"]
    fields = dict(rank=rank, name=f"tool-{rank}", full_name=f"owner{rank}/tool-{rank}",
                  url=f"https://github.com/owner{rank}/tool-{rank}", score=1000 - rank, meta=[f"별(★) {1000 - rank}개"],
                  original="A fast command line tool.", explanation=Explanation(**text, writer="fake-model"))
    return dg.Entry(**{**fields, **overrides})


# ── README 읽기 ──────────────────────────────────────────────────────────
class ReadmeTests(unittest.TestCase):
    def test_keeps_only_readable_text(self):
        text = github_api.readme_to_text(SAMPLE_README)
        for gone in ("img.shields.io", "pip install", "<p"):
            self.assertNotIn(gone, text)
        self.assertIn("takes only 12 seconds", text)

    def test_lead_paragraph_skips_headings_badges_and_lists(self):
        lead = github_api.lead_paragraph(github_api.readme_to_text(SAMPLE_README))
        self.assertTrue(lead.startswith("Tool is a blazing fast task runner"))

    def test_safe_homepage(self):
        repo_url = "https://github.com/a/b"
        self.assertEqual(dg.safe_homepage("example.com", repo_url), "https://example.com")
        for bad in ("https://github.com/a/b/", "javascript:alert(1)", None):
            self.assertEqual(dg.safe_homepage(bad, repo_url), "")


# ── 고르기와 검증 ────────────────────────────────────────────────────────
class PickTests(unittest.TestCase):
    def pick(self, candidates, backend=None, recent=(), readme=SAMPLE_README, **cfg):
        with tempfile.TemporaryDirectory() as tmp, quiet():
            writer = Writer(backend or FakeBackend(), Path(tmp) / "x.json", TODAY)
            return dg.pick(candidates, dg.Config(**cfg), set(recent), writer, lambda name: readme)

    def test_skips_recent_crowded_and_undocumented_repositories(self):
        same_owner = [dg.Candidate(make_repo(i, owner="BigCorp", name=f"app-{i}"), 9000, []) for i in range(3)]
        thin = dg.Candidate(make_repo(90, description="Tool", name="thin"), 8000, [])
        entries = self.pick([*same_owner, thin, *make_candidates(12), *make_candidates(12)], recent=["owner0/tool-0"], readme="x" * 190)
        self.assertEqual([e.full_name for e in entries], ["BigCorp/app-0", "BigCorp/app-1", *(f"owner{i}/tool-{i}" for i in range(1, 9))])
        self.assertEqual([e.rank for e in entries], list(range(1, 11)))

    def test_program_without_a_good_explanation_gives_way_to_the_next(self):
        entries = self.pick(make_candidates(12), FakeBackend(NoAnswer("SAFETY")))
        self.assertEqual(entries[0].full_name, "owner1/tool-1")
        self.assertEqual(len(entries), 10)

    def test_when_the_ai_is_down_the_original_text_is_kept(self):
        entries = self.pick(make_candidates(12), FakeBackend(answer(), OutOfService("서버가 붐벼요.", retry=True)))
        self.assertEqual([e.explanation is None for e in entries], [False] + [True] * 9)
        self.assertIn("A fast command line tool number 1", entries[1].original)
        dg.validate_entries(entries)


class ValidationTests(unittest.TestCase):
    def test_only_ten_complete_entries_pass(self):
        good = [make_entry(i) for i in range(1, 11)]
        dg.validate_entries(good)
        for label, bad in {
            "아홉 개": good[:9],
            "링크 없음": good[:9] + [make_entry(10, url="")],
            "소개 없음": good[:9] + [make_entry(10, original=" ")],
            "별 없음": good[:9] + [make_entry(10, score=0)],
            "중복": good[:9] + [make_entry(10, full_name=good[0].full_name)],
        }.items():
            with self.subTest(label), self.assertRaises(dg.DigestError):
                dg.validate_entries(bad)


# ── 본문 ─────────────────────────────────────────────────────────────────
class RenderTests(unittest.TestCase):
    def setUp(self):
        self.entries = [make_entry(i) for i in range(1, 11)]
        self.entries[0].name = "evil_<script>*tool*"
        self.entries[0].explanation.what[0] += " <script>alert(1)</script> | *별표*"
        self.entries[1].homepage = "https://example.com/docs"
        self.entries[2].explanation = None
        self.entries[2].original = "Uses <b>bold</b> text."
        self.notes = ["여기 https://github.com/a/b/settings 에서 등록하세요."]

    def test_markdown_has_ten_items_with_every_section(self):
        md = dg.render_markdown(PAGE, self.entries, NOW, self.notes)
        dg.validate_markdown(md)
        for heading in (dg.WHAT, dg.EXAMPLE, dg.WHY):
            self.assertEqual(md.count(f"### {heading}"), 9)
        self.assertIn("원문 소개: Uses \\<b\\>bold\\</b\\> text.", md)
        self.assertIn("- 홈페이지: <https://example.com/docs>", md)
        self.assertIn("2026-11-25(수) 03:00부터 2026-12-02(수) 03:00까지 (KST)", md)
        self.assertNotIn("<script>", md)
        self.assertIn("evil\\_\\<script\\>\\*tool\\*", md)

    def test_html_escapes_text_and_fits_in_gmail(self):
        page = dg.render_html(PAGE, self.entries, NOW, self.notes)
        self.assertNotIn("<script>", page)
        self.assertEqual(page.count("공식 링크:"), 10)
        self.assertEqual(page.count(dg.WHY), 9)
        self.assertIn('<a href="https://github.com/a/b/settings"', page)
        self.assertLess(len(page.encode()), 100_000)

    def test_footer_names_the_ai_only_when_it_wrote_something(self):
        self.assertIn("fake-model", " ".join(dg.footer_lines(self.entries, NOW)))
        self.assertNotIn("AI(", " ".join(dg.footer_lines([self.entries[2]], NOW)))


# ── 전체 흐름 ────────────────────────────────────────────────────────────
def collect(cfg, now, fetch):
    return iter(make_candidates(40)), lambda entries: ["덧붙인 안내"]


def fake_fetch(path, params=None, token="", **kwargs):
    return SAMPLE_README


class FlowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cfg = dg.Config(mail_from="sender@example.com", mail_to=["team@example.com"], smtp_password="x",
                             output_dir=self.root / "reports", data_dir=self.root / "data")

    def build(self, now=NOW, backend=None, key=True, **cfg):
        """key=False 면 AI 열쇠를 등록하지 않은 상태로 만듭니다."""
        for name, value in cfg.items():
            setattr(self.cfg, name, value)
        with quiet():
            return dg.build(self.cfg, PAGE, collect, now=now, fetch=fake_fetch, backend=(backend or FakeBackend()) if key else None)

    def report(self, stamp: str) -> str:
        return (self.root / "reports" / f"{stamp}.md").read_text(encoding="utf-8")

    def names(self, stamp: str) -> list[str]:
        return re.findall(r"^- 공식 링크: <https://github\.com/(\S+)>$", self.report(stamp), flags=re.M)

    def test_each_day_brings_ten_new_programs(self):
        self.assertEqual(self.build(), "2026-12-02")
        self.assertIn("덧붙인 안내", self.report("2026-12-02"))
        self.assertEqual(self.build(now=NOW + timedelta(hours=5)), "2026-12-02")       # 같은 날 다시 만들면 같은 10개
        self.assertEqual(self.names("2026-12-02"), [f"owner{i}/tool-{i}" for i in range(10)])
        self.build(now=NOW + timedelta(days=1))
        self.assertEqual(self.names("2026-12-03"), [f"owner{i}/tool-{i}" for i in range(10, 20)])
        later = self.build(now=NOW + timedelta(days=dg.REPEAT_DAYS))                    # 기간이 지나면 다시 나올 수 있습니다
        self.assertEqual(self.names(later)[:2], ["owner0/tool-0", "owner1/tool-1"])

    def test_dry_run_leaves_no_record(self):
        self.assertEqual(self.build(dry_run=True), "test")
        self.assertEqual([p.name for p in sorted((self.root / "reports").iterdir())], ["test.html", "test.md"])
        self.assertFalse((self.root / "data" / "introduced.json").exists())

    def test_when_the_ai_is_down_it_waits_until_noon_and_keeps_what_was_written(self):
        down = OutOfService("서버가 붐벼요.", retry=True)
        with self.assertRaises(dg.Postpone):
            self.build(backend=FakeBackend(answer(), answer(), down))
        self.assertFalse((self.root / "reports").exists())
        later = FakeBackend(down)
        self.build(now=NOW + timedelta(hours=9), backend=later)                         # 낮 12시
        md = self.report("2026-12-02")
        self.assertEqual(md.count(f"### {dg.WHY}"), 2)
        self.assertIn("8개에 쉬운 설명을 붙이지 못해", md)
        self.assertIn("서버가 붐벼요.", md)

    def test_without_a_key_it_sends_right_away_and_says_how_to_fix_it(self):
        md = self.report(self.build(key=False))
        self.assertIn("10개에 쉬운 설명을 붙이지 못해", md)
        self.assertIn("GEMINI\\_API\\_KEY", md)

    def test_without_a_key_saved_explanations_are_still_used(self):
        self.build(dry_run=True)
        md = self.report(self.build(key=False, dry_run=False))
        self.assertEqual(md.count(f"### {dg.WHY}"), 10)
        self.assertIn("오늘 설명은 미리 써 둔 것이에요.", md)
        self.assertIn("GEMINI\\_API\\_KEY", md)                                         # 다음 메일을 위해 안내는 남깁니다

    def test_too_few_repositories_is_an_error(self):
        with quiet(), self.assertRaises(dg.DigestError):
            dg.build(self.cfg, PAGE, lambda *a: (make_candidates(9), lambda e: []), now=NOW, fetch=fake_fetch, backend=FakeBackend())


class MainTests(unittest.TestCase):
    ENV = {"MAIL_FROM": "sender@example.com", "MAIL_TO": "team@example.com", "SMTP_PASSWORD": "x"}

    def run_main(self, *argv, env=ENV, build="2026-12-02"):
        """실제 만들기와 발송 대신 부른 기록만 남기고 (종료 코드, 만들었는지, 보냈는지, 워크플로에 넘긴 값)을 돌려줍니다."""
        with tempfile.TemporaryDirectory() as tmp, quiet(), \
                mock.patch.dict(os.environ, {**env, "GITHUB_OUTPUT": str(Path(tmp) / "out")}), \
                mock.patch.object(dg, "load_dotenv"), \
                mock.patch.object(dg, "build", side_effect=[build]) as built, mock.patch.object(dg, "deliver") as sent:
            code = dg.main(PAGE, collect, list(argv))
            out = Path(tmp) / "out"
            return code, built.called, sent.called, out.read_text(encoding="utf-8") if out.exists() else ""

    def test_modes(self):
        done = "ready=true\nreport=2026-12-02\n"
        self.assertEqual(self.run_main(), (0, True, True, done))
        self.assertEqual(self.run_main("--build-only"), (0, True, False, done))
        self.assertEqual(self.run_main("--send", "2026-12-02"), (0, False, True, done))
        self.assertEqual(self.run_main("--dry-run", env={}, build="test"), (0, True, False, "ready=true\nreport=test\n"))

    def test_postponing_is_not_a_failure(self):
        self.assertEqual(self.run_main(build=dg.Postpone("아직")), (0, True, False, "ready=false\n"))

    def test_problems_end_with_an_error_code(self):
        with mock.patch.dict(os.environ, {"MAIL_FROM": "", "MAIL_TO": "", "SMTP_PASSWORD": ""}):
            self.assertEqual(self.run_main(env={}), (1, False, False, ""))
        self.assertEqual(self.run_main(build=dg.DigestError("9개뿐"))[0], 1)


class ConfigTests(unittest.TestCase):
    def test_from_env_parses_values_and_strips_app_password(self):
        env = {"MAIL_FROM": "sender@example.com", "MAIL_TO": "a@example.com, b@example.com", "SMTP_PASSWORD": "abcd efgh ijkl mnop",
               "GEMINI_API_KEY": "g", "ANTHROPIC_API_KEY": "", "MAX_PER_OWNER": "3", "EXCLUDE_KEYWORDS": "Proxy, VPN"}
        with mock.patch.dict(os.environ, env, clear=True):
            cfg = dg.Config.from_env()
            self.assertEqual(dg.Config.from_env(no_llm=True).gemini_api_key, "")
        self.assertEqual(cfg.mail_to, ["a@example.com", "b@example.com"])
        self.assertEqual(cfg.smtp_password, "abcdefghijklmnop")
        self.assertEqual((cfg.gemini_api_key, cfg.anthropic_api_key, cfg.max_per_owner), ("g", "", 3))
        self.assertEqual(cfg.exclude_keywords, ("proxy", "vpn"))
        cfg.check()

    def test_check_reports_missing_or_malformed_values(self):
        with self.assertRaisesRegex(dg.ConfigError, "MAIL_FROM"):
            dg.Config().check()
        with self.assertRaises(dg.ConfigError):
            dg.Config(mail_from="sender@example.com", mail_to=["not-an-email"], smtp_password="x").check()
        dg.Config(dry_run=True).check()

    def test_load_dotenv_does_not_override_existing_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("# comment\nMAIL_TO=\"x@example.com\"\nexport SMTP_HOST=smtp.example.com\n"
                            "MAIL_FROM=file@example.com\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"MAIL_FROM": "env@example.com"}, clear=True):
                dg.load_dotenv(path)
                self.assertEqual((os.environ["MAIL_TO"], os.environ["SMTP_HOST"], os.environ["MAIL_FROM"]),
                                 ("x@example.com", "smtp.example.com", "env@example.com"))


class EmailTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dg.Config(mail_from="sender@example.com", mail_to=["a@example.com", "b@example.com"], smtp_password="secretpw")

    def send(self, *failures):
        with mock.patch.object(dg.smtplib, "SMTP_SSL") as smtp_cls, mock.patch.object(dg.time, "sleep"), quiet():
            server = smtp_cls.return_value
            server.login.side_effect = [*failures, None]
            dg.send_email(self.cfg, "보내는 이름", "제목", "# 본문", "<p>본문</p>")
        return server

    def test_builds_text_and_html_parts(self):
        server = self.send()
        server.login.assert_called_once_with("sender@example.com", "secretpw")
        msg = server.send_message.call_args.args[0]
        self.assertEqual((msg["To"], msg["Subject"]), ("a@example.com, b@example.com", "제목"))
        self.assertIn("보내는 이름", str(msg["From"]))
        self.assertIn("# 본문", msg.get_body(("plain",)).get_content())
        self.assertIn("<p>본문</p>", msg.get_body(("html",)).get_content())

    def test_connection_problems_are_retried_but_a_wrong_password_is_not(self):
        self.assertEqual(self.send(smtplib.SMTPServerDisconnected("끊김"), TimeoutError()).send_message.call_count, 1)
        with self.assertRaises(smtplib.SMTPAuthenticationError):
            self.send(smtplib.SMTPAuthenticationError(535, b"bad"))
        with self.assertRaises(TimeoutError):
            self.send(TimeoutError(), TimeoutError(), TimeoutError())


# ── 실행 시각 ────────────────────────────────────────────────────────────
class GateTests(unittest.TestCase):
    def decide(self, hour: int, minute: int = 0, event: str = "schedule", done: bool = False, **kwargs):
        now = datetime(2026, 12, 31, hour, minute, tzinfo=gate.KST)
        return gate.decide(now, event, "03:00", done, **kwargs)[:2]

    def test_schedule_runs_once_a_day_and_never_before_three(self):
        self.assertEqual(self.decide(2, 45), ("send", 15 * 60 + 1))
        self.assertEqual(self.decide(0, 10), ("send", 170 * 60 + 1))
        self.assertEqual(self.decide(3, 0), ("send", 0))
        self.assertEqual(self.decide(11, 5), ("send", 0))
        self.assertEqual(self.decide(2, 45, done=True), ("stop", 0))

    def test_manual_requests_start_at_once(self):
        self.assertEqual(self.decide(1, event="push", done=True, request="발송 1"), ("send", 0))
        self.assertEqual(self.decide(1, event="push", request="시험 발송"), ("test", 0))
        self.assertEqual(self.decide(1, event="push", request=""), ("stop", 0))
        self.assertEqual(self.decide(1, event="workflow_dispatch", dry_run=True), ("test", 0))
        self.assertEqual(self.decide(1, event="workflow_dispatch", done=True), ("send", 0))

    def test_result_is_passed_to_the_workflow(self):
        with tempfile.TemporaryDirectory() as tmp, quiet():
            out = Path(tmp) / "out"
            env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "DRY_RUN": "true", "GITHUB_OUTPUT": str(out), "START": "03:00"}
            with mock.patch.dict(os.environ, env):
                gate.main()
            self.assertEqual(out.read_text(encoding="utf-8"), "mode=test\nwait=0\n")


if __name__ == "__main__":
    unittest.main()
