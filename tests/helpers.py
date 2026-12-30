"""여러 테스트가 함께 쓰는 도구 (두 메일러의 공통 파일)."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import common  # noqa: E402
import explain  # noqa: E402

# 테스트가 GitHub Actions 안에서 돌 때도 실행 화면의 알림, 요약, 출력값을 건드리지 않게 합니다.
common.IN_ACTIONS = False
for name in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT", "GITHUB_REPOSITORY", "DRY_RUN"):
    os.environ.pop(name, None)

# 가짜 AI는 늘 같은 글을 주므로, 다른 글과 닮았는지 보는 규칙은 꺼 두고 따로 시험합니다.
ALIKE, explain.ALIKE = explain.ALIKE, 2
SAMPLE_HERO = "하준"


@contextlib.contextmanager
def quiet():
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        yield


def answer(**overrides) -> dict:
    """AI가 돌려주는 답. 기본값은 점검을 모두 통과하는 예시 답입니다."""
    return {**copy.deepcopy(explain.SAMPLE), **overrides}


def with_hero(value, hero: str):
    """예시 답의 주인공 이름을 바꿉니다."""
    return json.loads(json.dumps(value, ensure_ascii=False).replace(SAMPLE_HERO, hero))


class FakeBackend:
    """정해 둔 답을 차례로 돌려주는 가짜 AI. 답이 떨어지면 늘 통과하는 답을 줍니다."""

    def __init__(self, *answers, checks: bool = False):
        self.answers, self.checks = list(answers), checks
        self.calls: list[tuple[str, dict]] = []
        self.record = {}

    def ask(self, prompt, data, schema, careful=False):
        self.calls.append((prompt, copy.deepcopy(data)))
        if self.answers:
            item = self.answers.pop(0)
        elif prompt == explain.WRITE:
            item = answer()
        else:
            item = {"programs": [{"name": program["name"], "wrong": [], "caution": ""} for program in data["programs"]]}
        if isinstance(item, Exception):
            raise item
        return with_hero(item, data["hero"]) if prompt == explain.WRITE else item, "fake-model"
