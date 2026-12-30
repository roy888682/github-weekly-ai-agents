"""여러 테스트가 함께 쓰는 도구 (두 메일러의 공통 파일)."""

from __future__ import annotations

import contextlib
import copy
import io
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


@contextlib.contextmanager
def quiet():
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        yield


def answer(**overrides) -> dict:
    """AI가 돌려주는 답. 기본값은 점검을 모두 통과하는 예시 답입니다."""
    return {**copy.deepcopy(explain.SAMPLE), **overrides}


def verdict(*wrong: dict, caution: str = "") -> dict:
    """AI가 원문과 맞춰 본 결과. 기본값은 고칠 것이 없다는 답입니다."""
    return {"wrong": list(wrong), "caution": caution}


class FakeBackend:
    """정해 둔 답을 차례로 돌려주는 가짜 AI. 답이 떨어지면 늘 통과하는 답을 줍니다."""

    def __init__(self, *answers, checks: bool = False):
        self.answers, self.checks = list(answers), checks
        self.calls: list[tuple[str, dict]] = []
        self.record = {}

    def ask(self, prompt, data, schema):
        self.calls.append((prompt, copy.deepcopy(data)))
        item = self.answers.pop(0) if self.answers else (answer() if prompt == explain.WRITE else verdict())
        if isinstance(item, Exception):
            raise item
        return item, "fake-model"
