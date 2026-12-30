"""README 를 읽고 초등학생도 이해할 수 있는 설명을 씁니다 (두 메일러의 공통 파일).

AI에게 주는 부탁글은 prompts 폴더에 있습니다. 말투나 분량을 바꾸려면 prompts/write.md 를 고치세요.

지어낸 내용을 막는 방법
- AI에게는 저장소 설명과 README 만 근거로 줍니다. 이름, 링크, 별 수, 날짜는 AI가 아니라 digest.py 가 적습니다.
- 근거에 없는 숫자가 나오거나 형식이 어긋나면 고쳐 쓰게 합니다.
- 다 쓴 글을 몇 개씩 묶어 README 와 한 번 더 맞춰 보게 합니다. 근거 없는 문장만 고치고, 빠뜨린 주의할 점은 덧붙입니다.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from difflib import SequenceMatcher
from http.client import HTTPException
from pathlib import Path
from random import Random
from typing import Callable, Iterable, Optional
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from common import ROOT, clean_text, env_str, load_json, log, save_json, warn

README_CHARS = 20_000      # AI에게 보여 줄 README 길이. 넘으면 앞부분만 씁니다
TRIES = 3                  # 한 프로그램을 쓰게 할 최대 횟수
BATCH = 5                  # 원문과 맞춰 볼 때 한 번에 묶는 프로그램 수(무료 호출 횟수를 아낍니다)
ALIKE = 0.55               # 예제의 사정이 이보다 더 닮으면 베낀 것으로 봅니다(따로 쓴 글끼리는 0.47 이하였습니다)

# 예제의 주인공 이름. AI에게 맡기면 같은 이름만 되풀이해서 여기서 골라 줍니다.
HEROES = ("민지 서연 지우 도윤 예준 수빈 유진 현우 지민 은서 준호 소영 태윤 다은 건우 나연 시우 채원 재민 가은 "
          "동현 미경 영호 정숙 상훈 혜진 승현 보라 성민 경희 우진 하린 민석 윤아 세진 은지 창수 선미 규리 태호").split()

PROMPTS = ROOT / "prompts"
SAMPLE = json.loads((PROMPTS / "sample.json").read_text(encoding="utf-8"))
WRITE = (PROMPTS / "write.md").read_text(encoding="utf-8") + "\n" + json.dumps(SAMPLE, ensure_ascii=False, indent=1)
CHECK = (PROMPTS / "check.md").read_text(encoding="utf-8")


# ── 답의 형식과 점검 규칙 ────────────────────────────────────────────────
@dataclass
class Explanation:
    tagline: str           # 한 줄 소개
    what: list[str]        # 어떤 프로그램인지(문단). 주의할 점이 있으면 마지막 문단입니다
    situation: str         # 예제: 누가 어떤 일로 곤란한지
    steps: list[str]       # 예제: 쓰는 순서
    result: str            # 예제: 그래서 어떻게 됐는지
    reasons: list[str]     # 인기 이유(추측)
    hero: str = ""         # 예제의 주인공
    writer: str = ""       # 설명을 쓴 AI
    checked: bool = False  # 원문과 맞춰 봤는지

    @property
    def text(self) -> dict:
        return {key: getattr(self, key) for key in ("tagline", "what", "situation", "steps", "result", "reasons")}

    def to_check(self) -> dict:
        """원문과 맞춰 볼 글. 지어낸 사정(situation)은 뺍니다."""
        return {"한 줄 소개": self.tagline, "설명": self.what, "예제": [*self.steps, self.result], "인기 이유": self.reasons}


TEXT = {"type": "string"}
TEXTS = {"type": "array", "items": TEXT}


def _schema(**fields) -> dict:
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def _list_of(**fields) -> dict:
    return {"type": "array", "items": _schema(**fields)}


WRITE_SCHEMA = _schema(harmful=TEXT, tagline=TEXT, what=TEXTS, caution=TEXT, situation=TEXT, steps=TEXTS, result=TEXT, reasons=TEXTS)
CHECK_SCHEMA = _schema(programs=_list_of(name=TEXT, wrong=_list_of(sentence=TEXT, reason=TEXT, fixed=TEXT), caution=TEXT))

_GUESS_RE = re.compile(r"것 같|듯|거예요|겠|보여요|아닐까|추측|짐작|모양이|수도 있|때문일")
_COMMAND_RE = re.compile(r"\b(?:npm|npx|pip|pipx|brew|curl|docker|cargo|git clone|go install|uvx)\s+[a-z@./-]", re.I)


def clean(text) -> str:
    """줄바꿈, 굵은 글씨 표시, 단계 앞 번호 같은 군더더기를 걷어냅니다."""
    text = re.sub(r"\s+", " ", str(text).replace("**", "").replace("`", "")).strip()
    return re.sub(r"^(?:\d+ ?단계 ?[:.]|\d+[.)]|[-•])\s+", "", text)


def tidy(answer: dict) -> dict:
    return {key: [clean(item) for item in answer[key] if clean(item)] if kind is TEXTS else clean(answer[key])
            for key, kind in WRITE_SCHEMA["properties"].items()}


def numbers(text: str) -> set[str]:
    """글에 나온 숫자들. 20K, 12만처럼 줄여 쓴 숫자도 같은 숫자로 봅니다."""
    found = {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,.]*", text)}
    for amount, unit in re.findall(r"(\d+(?:\.\d+)?) ?([KkMm])\b", text):
        found.add(f"{float(amount) * (1_000 if unit in 'Kk' else 1_000_000):.0f}")
    found |= {f"{int(n) / 10_000:g}" for n in found if n.isdigit() and int(n) >= 10_000}
    return found


def _is_kana_or_hanja(ch: str) -> bool:
    return 0x3040 <= ord(ch) <= 0x30FF or 0x3400 <= ord(ch) <= 0x9FFF


def replaced(text: dict, old: str, new: str) -> dict:
    """글에서 문장 하나를 바꿉니다. 바꿔서 빈 칸이 된 단계나 이유는 지웁니다."""
    def swap(piece: str) -> str:
        return re.sub(r" {2,}", " ", piece.replace(old, new)).strip()

    return {key: [swap(item) for item in value if swap(item)] if isinstance(value, list) else swap(value)
            for key, value in text.items()}


def problems_in(text: dict, source: dict, others: Iterable[str] = (), strict: bool = True) -> list[str]:
    """AI가 쓴 설명의 문제를 찾습니다. others 는 앞서 쓴 예제의 사정들이고, strict 가 아니면 읽는 데 지장이 없는 문제는 봐줍니다."""
    what, situation, steps, reasons = " ".join(text["what"]), text["situation"], " ".join(text["steps"]), text["reasons"]
    told = " ".join([text["tagline"], what, text.get("caution", ""), *reasons])
    everything = " ".join([told, situation, steps, text["result"]])
    least_what, least_steps = (300, 170) if strict else (200, 100)
    problems = []
    if len(text["what"]) < 2 or len(what) < least_what:
        problems.append("what이 너무 짧다. 문단 2개, 문단마다 4~5문장으로 쓴다")
    if not 3 <= len(text["steps"]) <= 6 or len(situation) < 30 or len(steps) < least_steps or not text["result"]:
        problems.append("예제가 부족하다. situation 2~3문장, steps 4~5단계, result 1~2문장을 모두 쓰고, "
                        "단계마다 무엇을 누르거나 적으면 무엇이 보이는지 자세히 쓴다")
    if len(reasons) < 2:
        problems.append("reasons를 2~3개 쓴다")
    if not text["tagline"]:
        problems.append("tagline이 비어 있다")
    if re.search(r"https?://|www\.|[*#|<>]", re.sub(r"\b[CF]#", "", everything)):
        problems.append("인터넷 주소나 별표, 샵, 세로줄, 꺾쇠 기호를 썼다")
    letters = re.findall(r"[^\W\d_]", what)
    if sum("가" <= ch <= "힣" for ch in letters) < 0.6 * len(letters):
        problems.append("한국어로 옮기지 않은 부분이 많다")
    if foreign := "".join(ch for ch in everything if _is_kana_or_hanja(ch) and ch not in source["name"]):
        problems.append(f"한자나 일본 글자를 썼다. 한글로 풀어 쓴다: {foreign[:20]}")
    if extra := sorted(n for n in numbers(told) - numbers(" ".join(source.values())) if len(n) > 1):
        problems.append(f"소개글에 없는 숫자를 썼다: {', '.join(extra)}")
    if not strict:
        return problems
    if not (source["hero"] in situation and source["hero"] in steps):
        problems.append(f"situation과 steps에 주인공 {source['hero']}의 이름이 없다")
    if any(SequenceMatcher(None, situation, other, autojunk=False).ratio() > ALIKE for other in [*others, SAMPLE["situation"]]):
        problems.append("situation이 다른 프로그램의 예제와 거의 같다. 이 프로그램에 어울리는 다른 직업과 다른 사정으로 바꾼다")
    if len(text["tagline"]) > 45:
        problems.append("tagline이 길다. 30자 이내로 쓴다")
    if len(what) > 900:
        problems.append("what이 너무 길다. 문단마다 4~5문장으로 줄인다")
    if re.search(r"다[.!?](?:\s|$)", everything):
        problems.append("'~다.'로 끝나는 문장이 있다. 모두 '~요.'로 끝낸다")
    if re.search(r"readme|리드미", everything, re.I):
        problems.append("readme라는 낱말을 썼다. 필요하면 '소개글'이라고 쓴다")
    if _COMMAND_RE.search(everything):
        problems.append("설치 명령어를 썼다. 무엇을 하는지 말로만 쓴다")
    if not all(_GUESS_RE.search(reason) for reason in reasons):
        problems.append("reasons는 '~인 것 같아요'처럼 추측하는 말로 끝낸다")
    return problems


def no_worse(new: dict, old: dict, source: dict) -> bool:
    """고친 글에 없던 문제가 생기지 않았는지. 주의할 점을 덧붙이면 길어지니 길이는 따지지 않습니다."""
    before = problems_in(old, source)
    return all(problem in before or "너무 길다" in problem for problem in problems_in(new, source))


# ── AI 부르기 ────────────────────────────────────────────────────────────
class OutOfService(RuntimeError):
    """AI를 더 부를 수 없는 상태. 메시지는 메일에 그대로 싣고, retry 면 나중에 다시 해 볼 만합니다."""

    def __init__(self, message: str, retry: bool):
        super().__init__(message)
        self.retry = retry


class NoAnswer(RuntimeError):
    """이번 질문만 답을 받지 못한 경우(안전 규칙에 걸렸거나 형식이 깨진 답)."""


def quota_limits(detail: str) -> list[tuple[str, str]]:
    """Gemini가 한도를 넘었다고 답할 때(429) 적어 주는 한도. 예: [("하루", "20")]"""
    try:
        broken = [v for part in json.loads(detail)["error"]["details"] for v in part.get("violations", [])]
        return [("하루" if "PerDay" in v["quotaId"] else "분당", str(v.get("quotaValue", "?"))) for v in broken]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


class Gemini:
    """Google Gemini API 무료 등급. 모델마다 무료 한도가 따로라서, 막히면 쉬게 하고 다른 모델에게 묻습니다."""

    URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
    # 모델 → (생각하는 정도, 한 번 실행에 글을 쓰게 하는 최대 횟수). 글을 잘 쓰는 순서입니다.
    # 횟수가 있는 모델은 잘 쓰지만 무료 한도가 적어(helium 과 3.8-flash 는 하루 20번) 다른 메일러와 나눠 씁니다.
    # 횟수가 없는 모델은 한도가 넉넉한 대신 글이 엉성해서, 위의 모델이 모두 막혔을 때만 씁니다.
    MODELS = {
        "gemini-4-hydrogen": ("low", 7),
        "gemini-helium": ("low", 7),
        "gemini-3.8-flash": ("low", 3),
        "gemini-3.6-flash": ("low", 7),
        "gemini-3.5-flash-lite": ("high", None),
        "gemini-3.1-flash-lite": ("high", None),
    }
    PATIENCE = 240                 # 초. 잘 쓰는 모델이 모두 붐비면 이만큼 기다려 보고 나머지 모델을 씁니다
    PAUSE = 6                      # 초. 분당 호출 한도를 지키려고 띄우는 간격
    REST, LONGEST_REST = 60, 300   # 초. 막힌 모델을 쉬게 하는 시간. 거듭 막히면 두 배씩 늘립니다
    TIMEOUT = 330                  # 초. 답 하나를 기다리는 시간(붐빌 때는 5분 넘게 걸리기도 합니다)
    TIME_LIMIT = 100 * 60          # 초. 보통 30분 안팎. 넘으면 다음 실행에서 이어서 씁니다
    checks = True                  # 다 쓴 글을 원문과 한 번 더 맞춰 보게 할지

    def __init__(self, key: str, opener: Callable = urlopen, sleep: Callable = time.sleep, clock: Callable = time.monotonic):
        self.key, self.opener, self.sleep, self.clock = key, opener, sleep, clock
        self.ready = dict.fromkeys(self.MODELS, 0.0)   # 모델마다 다시 불러도 되는 시각
        self.next_call = 0.0                           # 어느 모델이든 다시 불러도 되는 시각
        self.calls: Counter = Counter()
        self.misses: Counter = Counter()               # 연달아 막힌 횟수
        self.deadline = clock() + self.TIME_LIMIT
        self.seconds: dict[str, list[int]] = defaultdict(list)    # 어떤 모델이 답하거나 막히는 데 걸린 시간

    @property
    def record(self) -> dict[str, int]:
        return {what: len(times) for what, times in self.seconds.items()}

    def _note(self, what: str, began: float) -> None:
        self.seconds[what].append(round(self.clock() - began))

    def request(self, model: str, prompt: str, data: dict, schema: dict, careful: bool) -> Request:
        level = self.MODELS[model][0]
        body = {
            "systemInstruction": {"parts": [{"text": prompt}]},
            "contents": [{"role": "user", "parts": [{"text": json.dumps(data, ensure_ascii=False)}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema,
                                 "maxOutputTokens": 32768, "thinkingConfig": {"thinkingLevel": "medium" if careful and level == "low" else level}},
        }
        return Request(self.URL.format(model), json.dumps(body).encode(), {"x-goog-api-key": self.key, "Content-Type": "application/json"})

    def ask(self, prompt: str, data: dict, schema: dict, careful: bool = False) -> tuple[dict, str]:
        """정해진 형식(JSON)의 답과 답한 모델 이름을 돌려줍니다. careful 이면 더 깊이 생각하게 하고, 횟수를 다 쓴 모델에게도 묻습니다."""
        asked = self.clock()
        broken: list[str] = []     # 이번 질문에 깨진 답을 준 모델
        while self.ready:
            now = self.clock()
            if now > self.deadline:
                raise OutOfService("AI의 답을 기다리는 시간이 너무 길어졌어요.", retry=True)
            good = [m for m in self.ready if self.MODELS[m][1] and (careful or self.calls[m] < self.MODELS[m][1])]
            spare = [m for m in self.ready if not self.MODELS[m][1]]
            when = {m: max(now, self.next_call, self.ready[m]) for m in good}
            when |= {m: max(now, self.next_call, self.ready[m], asked + self.PATIENCE if good else 0) for m in spare}
            if not when:
                break
            model = min(when, key=lambda m: (m in broken, when[m]))        # 함께 비어 있으면 앞의 모델
            self.sleep(when[model] - now)
            began = self.clock()
            self.next_call = began + self.PAUSE
            self.calls[model] += 1
            try:
                with self.opener(self.request(model, prompt, data, schema, careful), timeout=self.TIMEOUT) as resp:
                    parts = json.load(resp)["candidates"][0]["content"]["parts"]
                answer = json.loads("".join(part.get("text", "") for part in parts if not part.get("thought")))
            except HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                if "VERIFICATION_REQUIRED" in detail:
                    raise OutOfService("Google이 프로젝트 확인을 요구해요. https://aistudio.google.com/projects 에서 Verify project를 눌러 주세요.",
                                       retry=False) from exc
                if exc.code == 401 or "API_KEY" in detail:
                    raise OutOfService(f"AI 열쇠(GEMINI_API_KEY)가 거부됐어요(HTTP {exc.code}). 등록한 값을 다시 확인해 주세요.",
                                       retry=False) from exc
                limits = quota_limits(detail)
                self._rest(model, " ".join([f"HTTP {exc.code}", *(f"{span} 한도 {count}" for span, count in limits)]), began, clean_text(detail),
                           gone=exc.code in (400, 403, 404) or any(span == "하루" for span, _ in limits))
            except (OSError, HTTPException) as exc:
                self._rest(model, type(exc).__name__, began)
            except (ValueError, KeyError, IndexError, TypeError) as exc:  # 답은 왔는데 비었거나 형식이 깨진 경우
                self._note(f"{model} 답 깨짐", began)
                broken.append(model)
                if len(broken) >= 3:
                    raise NoAnswer(type(exc).__name__) from exc
            else:
                self._note(model, began)
                self.misses[model] = 0
                return answer, model
        raise OutOfService("AI 서버가 계속 응답하지 않았어요. 오늘 무료 사용량이 끝났거나 서버가 붐비는 때예요.", retry=True)

    def _rest(self, model: str, reason: str, began: float, detail: str = "", gone: bool = False) -> None:
        log(f"  · AI 응답 없음: {model} {reason} {detail[:200]}".rstrip())
        self._note(f"{model} {reason}", began)
        if gone:
            self.ready.pop(model, None)
        elif model in self.ready:
            self.ready[model] = self.clock() + min(self.REST * 2 ** self.misses[model], self.LONGEST_REST)
            self.misses[model] += 1


class Claude:
    """Claude API(유료). ANTHROPIC_API_KEY 를 등록했을 때만 Gemini 대신 씁니다."""

    checks = False

    def __init__(self, key: str, model: str, effort: str, client=None):
        import anthropic  # 선택 의존성: ANTHROPIC_API_KEY 를 설정했을 때만 필요합니다.

        self._anthropic = anthropic
        self.client = client or anthropic.Anthropic(api_key=key, max_retries=3, timeout=180.0)
        self.model, self.effort = model, effort
        self.record: Counter = Counter()

    def ask(self, prompt: str, data: dict, schema: dict, careful: bool = False) -> tuple[dict, str]:
        anthropic = self._anthropic
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                # 안전 분류기가 요청을 거절하면 서버가 대체 모델로 같은 요청을 다시 실행합니다.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
                system=prompt,
                messages=[{"role": "user", "content": json.dumps(data, ensure_ascii=False)}],
            )
        except anthropic.APIError as exc:
            settings = (anthropic.AuthenticationError, anthropic.PermissionDeniedError,
                        anthropic.NotFoundError, anthropic.BadRequestError)
            raise OutOfService(f"Claude API가 답하지 않았어요({type(exc).__name__}).",
                               retry=not isinstance(exc, settings)) from exc
        if response.stop_reason != "end_turn":  # 거절, 길이 초과
            raise NoAnswer(response.stop_reason)
        text = [block.text for block in response.content if block.type == "text"]
        try:
            answer = json.loads(text[-1])
        except (IndexError, ValueError) as exc:
            raise NoAnswer(type(exc).__name__) from exc
        self.record[self.model] += 1
        return answer, self.model


def make_backend(cfg):
    """설정에 있는 열쇠로 쓸 AI를 고릅니다. 열쇠가 없으면 None."""
    if cfg.anthropic_api_key:
        try:
            return Claude(cfg.anthropic_api_key, cfg.anthropic_model, cfg.anthropic_effort)
        except ImportError:
            warn("anthropic 패키지가 없어 Claude 를 쓰지 못합니다 (pip install -r requirements.txt).")
    return Gemini(cfg.gemini_api_key) if cfg.gemini_api_key else None


def secret_page() -> str:
    """Secret 을 등록하는 화면 주소(Actions 안에서는 이 저장소의 주소)."""
    repository = env_str("GITHUB_REPOSITORY")
    return f"https://github.com/{repository}/settings/secrets/actions/new" if repository else "저장소의 Settings"


# ── 쓰고 점검하기 ────────────────────────────────────────────────────────
class Writer:
    """설명을 받아 점검합니다. 통과한 설명은 파일에 남겨, 같은 날 다시 실행하면 그대로 씁니다. 무엇을 고쳤는지도 함께 남깁니다."""

    def __init__(self, backend, path: Path, today: date):
        self.backend, self.path, self.today = backend, path, today.isoformat()
        self.saved: dict[str, Explanation] = {}
        self.sources: dict[str, dict] = {}     # 프로그램마다 AI에게 보여 준 원문
        self.trouble, self.retry = "", False   # AI를 쓸 수 없는 이유와, 나중에 다시 해 볼 만한지
        self.notes: list[str] = []             # 다시 쓰게 하거나 고친 기록
        saved = load_json(path)
        if saved.get("date") == self.today:
            self.saved = {name: Explanation(**item) for name, item in saved["programs"].items()}
        if backend is None:
            self.trouble = f"쉬운 설명을 쓰는 AI의 열쇠(GEMINI_API_KEY)가 아직 등록되지 않았어요. {secret_page()} 에서 등록해야 다음 메일에 쉬운 설명이 붙어요."

    def explain(self, full_name: str, description: str, readme: str) -> Optional[Explanation]:
        """설명을 돌려줍니다. 이 프로그램만 못 썼으면 None, AI를 못 쓰는 상태면 None 이고 trouble 에 이유가 남습니다."""
        source = {"name": full_name, "description": description, "readme": readme[:README_CHARS]}
        self.sources[full_name] = source
        if full_name in self.saved or self.trouble:
            return self.saved.get(full_name)
        used, others = {item.hero for item in self.saved.values()}, [item.situation for item in self.saved.values()]
        hero = Random(self.today + full_name).choice([name for name in HEROES if name not in used])
        asked = {**source, "name": full_name.split("/")[-1], "hero": hero}
        again: dict = {}
        try:
            for turn in range(TRIES):
                answer, model = self.backend.ask(WRITE, {**asked, **again}, WRITE_SCHEMA)
                answer = tidy(answer)
                if reason := answer.pop("harmful"):
                    self.note(f"{full_name} 소개하지 않음: {reason[:200]}")
                    return None
                problems = problems_in(answer, asked, others, strict=turn < TRIES - 1)
                if not problems:
                    caution = answer.pop("caution")
                    answer["what"] += [caution] if caution else []
                    self.saved[full_name] = Explanation(**answer, hero=hero, writer=model)
                    return self.saved[full_name]
                self.note(f"{full_name} 다시 씀({model}): {' / '.join(problems)[:400]}")
                again = {"draft": answer, "problems": problems}
        except (NoAnswer, KeyError, TypeError) as exc:
            self.note(f"{full_name} 답을 받지 못함: {type(exc).__name__} {exc}")
        except OutOfService as exc:
            self.trouble, self.retry = str(exc), exc.retry
            warn(f"AI를 쓸 수 없어 설명 쓰기를 멈춥니다: {exc}")
        finally:
            self.save()
        return None

    def review(self) -> None:
        """다 쓴 글을 몇 개씩 묶어 원문과 맞춰 보게 합니다. 점검할 AI가 없으면 쓴 그대로 둡니다."""
        if self.trouble or not self.backend.checks:
            return
        waiting = [name for name in self.sources if name in self.saved and not self.saved[name].checked]
        for start in range(0, len(waiting), BATCH):
            names = waiting[start:start + BATCH]
            programs = [{**self.sources[name], "text": self.saved[name].to_check()} for name in names]
            try:
                answer, _ = self.backend.ask(CHECK, {"programs": programs}, CHECK_SCHEMA, careful=True)
                for verdict in answer["programs"]:
                    if verdict["name"] in names:
                        self.correct(verdict["name"], verdict)
            except (NoAnswer, OutOfService, KeyError, TypeError) as exc:
                self.note(f"원문과 맞춰 보지 못함({', '.join(names)}): {type(exc).__name__} {exc}")
            self.save()

    def correct(self, full_name: str, verdict: dict) -> None:
        """짚어 준 문장만 고치고 빠뜨린 주의할 점을 덧붙입니다. 규칙에 어긋나는 문장은 넣지 않습니다."""
        item = self.saved[full_name]
        source = {**self.sources[full_name], "hero": item.hero}
        for wrong in verdict["wrong"]:
            sentence, reason, fixed = clean(wrong["sentence"]), clean(wrong["reason"]), clean(wrong["fixed"])
            changed = replaced(item.text, sentence, fixed) if len(sentence) > 5 else item.text
            done = changed != item.text and no_worse(changed, item.text, source)
            if done:
                vars(item).update(changed)
            self.note(f"{full_name} {'고침' if done else '고치지 않음'}: {sentence} → {fixed or '(뺌)'} ({reason})")
        if caution := clean(verdict["caution"]):
            done = no_worse({**item.text, "what": [*item.what, caution]}, item.text, source)
            if done:
                item.what.append(caution)
            self.note(f"{full_name} {'덧붙임' if done else '덧붙이지 않음'}: {caution}")
        item.checked = True

    def note(self, text: str) -> None:
        log(f"  · {text}")
        self.notes.append(text)

    def save(self) -> None:
        save_json(self.path, {"date": self.today, "programs": {name: asdict(item) for name, item in self.saved.items()},
                              "notes": self.notes, "seconds": getattr(self.backend, "seconds", {})})
