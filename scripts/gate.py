"""지금 메일을 만들 차례인지 판단합니다(표준 라이브러리만 사용, 두 메일러의 공통 부분).

GitHub 예약 실행은 몇 시간씩 늦게 시작되기도 합니다. 그래서 한 번만 예약하지 않고 매시간 깨어나 확인합니다.
- 오늘(한국 시간) 리포트가 이미 있으면 아무것도 하지 않습니다.
- 보낼 시각(환경 변수 START) 전에 깨어났으면 그 시각까지 기다렸다가 시작합니다.
- data/run-now.txt 에 '발송'이나 '시험'이라고 적어 올리거나 Actions 탭에서 직접 실행하면 바로 시작합니다.

결과는 GITHUB_OUTPUT 으로 넘깁니다. mode: send(만들어 보내기) · test(시험, 메일 없음) · stop(할 일 없음), wait: 기다릴 초
"""

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))


def decide(now: datetime, event: str, start: str, done: bool, request: str = "", dry_run: bool = False) -> tuple[str, int, str]:
    if event == "push":
        if "시험" in request:
            return "test", 0, "시험 요청을 받았습니다"
        if "발송" in request:
            return "send", 0, "발송 요청을 받았습니다"
        return "stop", 0, "run-now.txt 에 '발송'이나 '시험'이 없습니다"
    if event == "workflow_dispatch":
        return "test" if dry_run else "send", 0, "직접 실행했습니다"
    if done:
        return "stop", 0, "오늘 리포트가 이미 있습니다"
    hour, minute = map(int, start.split(":"))
    left = (now.replace(hour=hour, minute=minute, second=0, microsecond=0) - now).total_seconds()
    if left > 0:
        return "send", int(left) + 1, f"{start}까지 {left / 60:.0f}분 기다렸다가 시작합니다"
    return "send", 0, "오늘 첫 차례입니다"


def main() -> None:
    now = datetime.now(KST)
    request = ROOT / "data" / "run-now.txt"
    mode, wait, reason = decide(
        now, os.environ.get("GITHUB_EVENT_NAME", ""), os.environ.get("START", "03:00"),
        done=(ROOT / "reports" / f"{now:%Y-%m-%d}.md").exists(),
        request=request.read_text(encoding="utf-8") if request.exists() else "",
        dry_run=os.environ.get("DRY_RUN") == "true")
    print(f"{now:%Y-%m-%d %H:%M} KST — {reason}")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as fh:
            fh.write(f"mode={mode}\nwait={wait}\n")


if __name__ == "__main__":
    main()
