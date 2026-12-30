"""explain.py 단위 테스트 — 가짜 AI로 점검 규칙과 모델 바꾸기를 검증합니다 (두 메일러의 공통 파일)."""

from __future__ import annotations

import io
import json
import os
import re
import sys
import tempfile
import types
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

from helpers import FakeBackend, answer, quiet, verdict

import explain as ex
from digest import Config

TODAY = date(2026, 12, 2)
SOURCE = {"name": "tool", "description": "Reads photos.", "readme": ""}
SAMPLE = ex.SAMPLE


# ── 설명 점검 규칙 ───────────────────────────────────────────────────────
class RuleTests(unittest.TestCase):
    def test_the_sample_shown_to_the_ai_follows_our_own_rules(self):
        self.assertEqual(ex.problems_in(ex.tidy(answer()), SOURCE), [])

    def test_serious_problems_are_never_forgiven(self):
        cases = {
            "짧은 설명": answer(what=["짧아요.", "너무 짧아요."]),
            "문단 하나": answer(what=[" ".join(SAMPLE["what"])]),
            "예제 없음": answer(steps=["켜요."]),
            "이유 없음": answer(reasons=[]),
            "한 줄 소개 없음": answer(tagline=""),
            "주소": answer(result="자세한 내용은 https://example.com 에 있어요."),
            "기호": answer(result="# 끝났어요."),
            "번역 안 함": answer(what=["This tool reads every word in a photo and types it for you. " * 3] * 2),
            "한자": answer(result="사진 속 글자를 完璧하게 읽었어요."),
            "지어낸 숫자": answer(reasons=["한 번에 사진을 500장씩 읽어서 인기인 것 같아요.", SAMPLE["reasons"][1]]),
        }
        for label, broken in cases.items():
            with self.subTest(label):
                self.assertTrue(ex.problems_in(broken, SOURCE, strict=False))

    def test_style_problems_are_forgiven_only_on_the_last_try(self):
        cases = {
            "반말": answer(result="하루 걸릴 일이 금방 끝났다."),
            "추측 아님": answer(reasons=["사람들이 좋아해요.", "아주 편리해요."]),
            "설치 명령어": answer(result="pip install tool 이라고 쓰면 끝나요."),
            "readme": answer(result="README에 자세히 나와요."),
            "긴 한 줄": answer(tagline="아주 " * 20 + "긴 소개"),
        }
        for label, broken in cases.items():
            with self.subTest(label):
                self.assertTrue(ex.problems_in(broken, SOURCE))
                self.assertEqual(ex.problems_in(broken, SOURCE, strict=False), [])

    def test_numbers_written_differently_are_the_same(self):
        told = answer(reasons=["2만 명이 쓰고 12만 번 내려받아서 인기인 것 같아요.", SAMPLE["reasons"][1]])
        self.assertEqual(ex.problems_in(told, {**SOURCE, "readme": "20K users and 120,000 downloads"}), [])
        self.assertEqual(ex.numbers("1.5M and 2,000"), {"1.5", "1500000", "150", "2000"})

    def test_names_keep_their_own_letters(self):
        self.assertEqual(ex.problems_in(answer(result="C#으로 만든 게임도 잘 돌아가요."), SOURCE), [])
        self.assertEqual(ex.problems_in(answer(result="漢字로 글자를 다 읽었어요."), {**SOURCE, "name": "漢字"}), [])

    def test_tidy_removes_step_numbers_bold_and_line_breaks(self):
        cleaned = ex.tidy(answer(steps=["1. **켜요**.", "2단계: 사진을\n넣어요.", " ", "- 기다려요."], tagline=" 한 줄 \n소개 "))
        self.assertEqual(cleaned["steps"], ["켜요.", "사진을 넣어요.", "기다려요."])
        self.assertEqual(cleaned["tagline"], "한 줄 소개")


# ── AI 부르기 ────────────────────────────────────────────────────────────
class FakeWeb:
    """urlopen 대신 쓰는 가짜. 정해 둔 답이나 오류를 차례로 돌려줍니다."""

    def __init__(self, *responses, seconds: float = 0):
        self.responses, self.requests, self.now = list(responses), [], 0.0
        self.seconds = seconds      # 답 하나에 걸리는 시간

    def open(self, request, timeout):
        self.requests.append(request)
        self.now += self.seconds
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return io.BytesIO(json.dumps(item).encode())

    def sleep(self, seconds):
        self.now += seconds

    def gemini(self) -> ex.Gemini:
        return ex.Gemini("test-key", opener=self.open, sleep=self.sleep, clock=lambda: self.now)

    def models(self) -> list[str]:
        return [re.search(r"models/([^:]+):", r.full_url)[1] for r in self.requests]


def reply(value) -> dict:
    return {"candidates": [{"content": {"parts": [{"text": "생각", "thought": True}, {"text": json.dumps(value)}]}}]}


def http_error(code: int, body: str = "{}") -> HTTPError:
    return HTTPError("https://example.com", code, "error", {}, io.BytesIO(body.encode()))


class GeminiTests(unittest.TestCase):
    FIRST, SECOND = ex.Gemini.MODELS[:2]

    def ask(self, web: FakeWeb, gemini=None):
        with quiet():
            return (gemini or web.gemini()).ask("부탁", {"name": "도구"}, ex.WRITE_SCHEMA)

    def test_request_shape_and_answer(self):
        web = FakeWeb(reply({"ok": 1}))
        self.assertEqual(self.ask(web), ({"ok": 1}, self.FIRST))
        body = json.loads(web.requests[0].data)
        self.assertEqual(web.requests[0].get_header("X-goog-api-key"), "test-key")
        self.assertNotIn("test-key", web.requests[0].full_url)
        self.assertEqual(body["generationConfig"]["responseJsonSchema"], ex.WRITE_SCHEMA)
        self.assertEqual(json.loads(body["contents"][0]["parts"][0]["text"]), {"name": "도구"})

    def test_busy_model_rests_while_the_next_one_answers(self):
        web = FakeWeb(http_error(503), reply(1), reply(2))
        gemini = web.gemini()
        self.assertEqual([self.ask(web, gemini)[1] for _ in range(2)], [self.SECOND] * 2)
        web.now += gemini.REST
        web.responses = [reply(3)]
        self.assertEqual(self.ask(web, gemini)[1], self.FIRST)

    def test_remembers_how_often_and_how_long(self):
        web = FakeWeb(http_error(503), reply(1), reply(2), seconds=20)
        gemini = web.gemini()
        for _ in range(2):
            self.ask(web, gemini)
        self.assertEqual(gemini.seconds, {f"{self.FIRST} HTTP 503": [20], self.SECOND: [20, 20]})
        self.assertEqual(gemini.record, {f"{self.FIRST} HTTP 503": 1, self.SECOND: 2})

    def test_calls_are_spaced_but_slow_answers_need_no_extra_wait(self):
        for seconds, total in ((1, 6 + 1), (20, 20 + 20)):
            web = FakeWeb(reply(1), reply(2), seconds=seconds)
            gemini = web.gemini()
            for _ in range(2):
                self.ask(web, gemini)
            self.assertEqual(web.now, total)

    def test_waits_for_a_better_model_rather_than_using_the_smallest(self):
        web = FakeWeb(http_error(503), http_error(503), http_error(503), reply(1))
        self.assertEqual(self.ask(web)[1], self.FIRST)
        self.assertEqual((web.models(), web.now), ([*ex.Gemini.MODELS[:3], self.FIRST], ex.Gemini.REST))

    def test_model_with_no_daily_quota_left_is_dropped_but_a_minute_limit_only_rests(self):
        def limit(name, value):
            return http_error(429, json.dumps({"error": {"details": [{"violations": [
                {"quotaId": f"GenerateRequests{name}PerProjectPerModel-FreeTier", "quotaValue": value}]}]}}))

        web = FakeWeb(limit("PerDay", "20"), limit("PerMinute", "5"), reply(1))
        gemini = web.gemini()
        self.ask(web, gemini)
        self.assertNotIn(self.FIRST, gemini.ready)
        self.assertIn(self.SECOND, gemini.ready)
        self.assertEqual(list(gemini.record)[:2], [f"{self.FIRST} HTTP 429 하루 한도 20", f"{self.SECOND} HTTP 429 분당 한도 5"])

    def test_missing_model_is_dropped_at_once(self):
        web = FakeWeb(http_error(404), reply(1))
        gemini = web.gemini()
        self.ask(web, gemini)
        self.assertNotIn(self.FIRST, gemini.ready)

    def test_gives_up_when_every_model_keeps_failing(self):
        web = FakeWeb(*[http_error(429) if i % 2 else URLError("timeout") for i in range(100)])
        with self.assertRaises(ex.OutOfService) as ctx:
            self.ask(web)
        self.assertTrue(ctx.exception.retry)
        self.assertEqual(len(web.requests), len(ex.Gemini.MODELS) * ex.Gemini.MAX_MISSES)

    def test_stops_at_the_time_limit(self):
        web = FakeWeb()
        gemini = web.gemini()
        web.now = gemini.TIME_LIMIT + 1
        with self.assertRaises(ex.OutOfService) as ctx:
            self.ask(web, gemini)
        self.assertTrue(ctx.exception.retry)

    def test_rejected_key_is_not_retried(self):
        for error in (http_error(400, '{"reason": "API_KEY_INVALID"}'), http_error(403, "FREE_TIER_VERIFICATION_REQUIRED")):
            web = FakeWeb(error)
            with self.assertRaises(ex.OutOfService) as ctx:
                self.ask(web)
            self.assertFalse(ctx.exception.retry)
            self.assertEqual(len(web.requests), 1)

    def test_blocked_or_broken_answers_skip_only_this_program(self):
        web = FakeWeb({"promptFeedback": {"blockReason": "SAFETY"}}, {"candidates": []}, {"candidates": [{}]})
        gemini = web.gemini()
        with self.assertRaises(ex.NoAnswer):
            self.ask(web, gemini)
        self.assertEqual(set(gemini.ready), set(gemini.MODELS))
        self.assertEqual(len(set(web.models())), 3)


def fake_anthropic_module() -> types.ModuleType:
    """anthropic SDK 의 예외 계층만 흉내 낸 가짜 모듈(테스트 환경에 SDK 가 없어도 동작)."""
    module = types.ModuleType("anthropic")
    module.APIError = type("APIError", (Exception,), {})
    for name in ("BadRequestError", "AuthenticationError", "PermissionDeniedError", "NotFoundError", "RateLimitError"):
        setattr(module, name, type(name, (module.APIError,), {}))
    return module


class ClaudeTests(unittest.TestCase):
    def setUp(self):
        self.fake = fake_anthropic_module()
        patcher = mock.patch.dict(sys.modules, {"anthropic": self.fake})
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, response):
        create = mock.Mock(side_effect=[response])
        client = types.SimpleNamespace(beta=types.SimpleNamespace(messages=types.SimpleNamespace(create=create)))
        return ex.Claude("test-key", "claude-opus-5-5", "medium", client=client), create

    @staticmethod
    def response(text: str, stop_reason: str = "end_turn"):
        return types.SimpleNamespace(stop_reason=stop_reason, content=[
            types.SimpleNamespace(type="thinking", thinking=""), types.SimpleNamespace(type="text", text=text)])

    def test_request_shape_and_answer(self):
        claude, create = self.make(self.response('{"ok": 1}'))
        self.assertEqual(claude.ask("부탁", {"name": "도구"}, ex.WRITE_SCHEMA), ({"ok": 1}, "claude-opus-5-5"))
        sent = create.call_args.kwargs
        self.assertEqual(sent["fallbacks"], "default")
        self.assertIn("server-side-fallback-2026-07-01", sent["betas"])
        self.assertEqual(sent["output_config"], {"effort": "medium", "format": {"type": "json_schema", "schema": ex.WRITE_SCHEMA}})

    def test_refusal_or_cut_off_answer_skips_only_this_program(self):
        for response in (self.response("", "refusal"), self.response('{"ok"', "max_tokens"), self.response("글")):
            with self.assertRaises(ex.NoAnswer):
                self.make(response)[0].ask("부탁", {}, ex.WRITE_SCHEMA)

    def test_setting_errors_are_not_retried_but_limits_are(self):
        for name, retry in (("AuthenticationError", False), ("BadRequestError", False), ("RateLimitError", True), ("APIError", True)):
            with self.subTest(name), self.assertRaises(ex.OutOfService) as ctx:
                self.make(getattr(self.fake, name)("x"))[0].ask("부탁", {}, ex.WRITE_SCHEMA)
            self.assertEqual(ctx.exception.retry, retry)

    def test_claude_is_used_only_when_its_key_exists(self):
        self.fake.Anthropic = mock.Mock()
        self.assertIsInstance(ex.make_backend(Config(anthropic_api_key="a", gemini_api_key="g")), ex.Claude)
        self.assertIsInstance(ex.make_backend(Config(gemini_api_key="g")), ex.Gemini)
        self.assertIsNone(ex.make_backend(Config()))


# ── 쓰고 점검하기 ────────────────────────────────────────────────────────
class WriterTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "data" / "explanations.json"

    def writer(self, *answers, checks: bool = False, today: date = TODAY) -> ex.Writer:
        return ex.Writer(FakeBackend(*answers, checks=checks), self.path, today)

    def explain(self, writer: ex.Writer, name: str = "owner/tool"):
        with quiet():
            return writer.explain(name, "Reads photos.", "A long story about photos.")

    def test_same_day_reuses_the_saved_text_and_the_next_day_starts_over(self):
        first = self.writer(checks=True)
        written = self.explain(first)
        self.assertEqual((written.tagline, written.writer), (SAMPLE["tagline"], "fake-model"))
        self.assertEqual([prompt for prompt, _ in first.backend.calls], [ex.WRITE, ex.CHECK])
        again = self.writer()
        self.assertEqual(self.explain(again), written)
        self.assertEqual(again.backend.calls, [])
        self.assertEqual(self.writer(today=TODAY + timedelta(days=1)).saved, {})

    def test_rule_violations_are_sent_back(self):
        writer = self.writer(answer(reasons=[]))
        self.assertIsNotNone(self.explain(writer))
        self.assertIn("reasons", writer.backend.calls[1][1]["problems"][0])
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertRegex(" | ".join(saved["notes"]), r"^owner/tool 다시 씀: reasons[^|]+$")

    def test_only_sentences_that_differ_from_the_readme_are_changed(self):
        steps, first = SAMPLE["steps"], SAMPLE["situation"].split(". ")[0] + "."
        writer = self.writer(answer(), verdict(
            {"sentence": steps[1], "reason": "끌어다 놓기는 없다", "fixed": "프로그램을 켜고 사진을 골라요."},
            {"sentence": first, "reason": "없어도 된다", "fixed": ""},
            {"sentence": "본문에 없는 문장이에요.", "reason": "버려야 한다", "fixed": "들어가면 안 돼요."}), checks=True)
        written = self.explain(writer)
        self.assertEqual(written.steps, [steps[0], "프로그램을 켜고 사진을 골라요.", *steps[2:]])
        self.assertEqual(written.situation, SAMPLE["situation"].removeprefix(first).strip())
        self.assertEqual((written.what, written.result, written.reasons), (SAMPLE["what"], SAMPLE["result"], SAMPLE["reasons"]))
        self.assertEqual((len(writer.backend.calls), len(writer.notes)), (2, 2))

    def test_a_missing_warning_is_added(self):
        writer = self.writer(answer(), verdict(caution="다만 아직 시험 단계라 읽지 못하는 사진도 있어요."), checks=True)
        self.assertEqual(self.explain(writer).what, [*SAMPLE["what"], "다만 아직 시험 단계라 읽지 못하는 사진도 있어요."])
        self.assertEqual((len(writer.backend.calls), len(writer.notes)), (2, 1))

    def test_a_correction_that_breaks_the_rules_is_written_again_and_checked_again(self):
        writer = self.writer(answer(), verdict({"sentence": SAMPLE["reasons"][0], "reason": "근거 없음", "fixed": ""}),
                             answer(), checks=True)
        self.assertIsNotNone(self.explain(writer))
        self.assertEqual([prompt == ex.CHECK for prompt, _ in writer.backend.calls], [False, True, False, True])
        self.assertIn("reasons", writer.backend.calls[2][1]["problems"][0])

    def test_gives_up_on_one_program_after_four_bad_answers(self):
        writer = self.writer(*[answer(reasons=[])] * ex.TRIES)
        self.assertIsNone(self.explain(writer))
        self.assertEqual((len(writer.backend.calls), writer.trouble), (ex.TRIES, ""))
        self.assertIsNotNone(self.explain(writer, "owner/other"))

    def test_unanswered_or_harmful_program_does_not_stop_the_others(self):
        writer = self.writer(ex.NoAnswer("SAFETY"), answer(harmful="남의 컴퓨터를 망가뜨려요."))
        self.assertIsNone(self.explain(writer))
        self.assertIsNone(self.explain(writer, "owner/virus"))
        self.assertEqual(writer.trouble, "")
        self.assertIsNotNone(self.explain(writer, "owner/other"))

    def test_stops_calling_when_the_service_is_down(self):
        writer = self.writer(ex.OutOfService("서버가 붐벼요.", retry=True))
        self.assertIsNone(self.explain(writer))
        self.assertIsNone(self.explain(writer, "owner/other"))
        self.assertEqual((len(writer.backend.calls), writer.trouble, writer.retry), (1, "서버가 붐벼요.", True))

    def test_without_a_key_it_says_where_to_register(self):
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "someone/mailer"}):
            writer = ex.Writer(None, self.path, TODAY)
        self.assertIsNone(self.explain(writer))
        self.assertIn("https://github.com/someone/mailer/settings/secrets/actions/new", writer.trouble)
        self.assertFalse(writer.retry)

    def test_earlier_examples_are_shown_to_avoid_the_same_hero(self):
        writer = self.writer()
        self.explain(writer, "a/one")
        self.explain(writer, "b/two")
        self.assertEqual(writer.backend.calls[1][1]["others"], [SAMPLE["situation"]])


if __name__ == "__main__":
    unittest.main()
