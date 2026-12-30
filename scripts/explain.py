"""README 를 읽고 초등학생도 이해할 수 있는 설명을 씁니다 (두 메일러의 공통 파일).

AI에게 주는 부탁글은 prompts 폴더에 있습니다. 말투나 분량을 바꾸려면 prompts/write.md 를 고치세요.

지어낸 내용을 막는 방법
- AI에게는 저장소 설명과 README 만 근거로 줍니다. 이름, 링크, 별 수, 날짜는 AI가 아니라 digest.py 가 적습니다.
- 근거에 없는 숫자가 나오거나 형식이 어긋나면 고쳐 쓰게 합니다.
- 다 쓴 글을 README 와 한 번 더 맞춰 보게 합니다. 근거 없는 문장은 그 문장만 고치고, 빠뜨린 주의할 점은 덧붙입니다.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from http.client import HTTPException
from pathlib import Path
from typing import Callable, Optional
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from common import ROOT, clean_text, env_str, load_json, log, save_json, warn

README_CHARS = 20_000      # AI에게 보여 줄 README 길이. 넘으면 앞부분만 씁니다
TRIES = 4                  # 한 프로그램을 다시 쓰게 할 최대 횟수

PROMPTS = ROOT / "prompts"
SAMPLE = json.loads((PROMPTS / "sample.json").read_text(encoding="utf-8"))
WRITE = (PROMPTS / "write.md").read_text(encoding="utf-8") + "\n" + json.dumps(SAMPLE, ensure_ascii=False, indent=1)
CHECK = (PROMPTS / "check.md").read_text(encoding="utf-8")


# ── 답의 형식과 점검 규칙 ────────────────────────────────────────────────
@dataclass
class Explanation:
    tagline: str           # 한 줄 소개
    what: list[str]        # 어떤 프로그램인지(문단)
    situation: str         # 예제: 누가 어떤 일로 곤란한지
    steps: list[str]       # 예제: 쓰는 순서
    result: str            # 예제: 그래서 어떻게 됐는지
    reasons: list[str]     # 인기 이유(추측)
    writer: str = ""       # 설명을 쓴 AI


TEXT = {"type": "string"}
TEXTS = {"type": "array", "items": TEXT}


def _schema(**fields) -> dict:
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


WRITE_SCHEMA = _schema(harmful=TEXT, tagline=TEXT, what=TEXTS, situation=TEXT, steps=TEXTS, result=TEXT, reasons=TEXTS)
CHECK_SCHEMA = _schema(wrong={"type": "array", "items": _schema(sentence=TEXT, reason=TEXT, fixed=TEXT)}, caution=TEXT)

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


def story(answer: dict) -> str:
    return " ".join([*answer["what"], answer["situation"], *answer["steps"], answer["result"], *answer["reasons"]])


def replaced(answer: dict, old: str, new: str) -> dict:
    """글에서 문장 하나를 바꿉니다. 바꿔서 빈 칸이 된 단계나 이유는 지웁니다."""
    def swap(text: str) -> str:
        return re.sub(r" {2,}", " ", text.replace(old, new)).strip()

    return {key: [swap(item) for item in value if swap(item)] if isinstance(value, list) else swap(value)
            for key, value in answer.items()}


def problems_in(answer: dict, source: dict, strict: bool = True) -> list[str]:
    """AI가 쓴 설명의 문제를 찾습니다. strict 가 아니면 읽는 데 지장이 없는 말투 문제는 봐줍니다."""
    what, steps, reasons = " ".join(answer["what"]), answer["steps"], answer["reasons"]
    everything = answer["tagline"] + " " + story(answer)
    problems = []
    if len(answer["what"]) < 2 or len(what) < 200:
        problems.append("what이 너무 짧다. 문단 2개, 문단마다 3~5문장으로 쓴다")
    if not 3 <= len(steps) <= 6 or len(answer["situation"]) < 30 or len(" ".join(steps)) < 100 or not answer["result"]:
        problems.append("예제가 부족하다. situation 2~3문장, steps 4~5단계, result 1~2문장을 모두 쓴다")
    if len(reasons) < 2:
        problems.append("reasons를 2~3개 쓴다")
    if not answer["tagline"]:
        problems.append("tagline이 비어 있다")
    if re.search(r"https?://|www\.|[*#|<>]", re.sub(r"\b[CF]#", "", everything)):
        problems.append("인터넷 주소나 별표, 샵, 세로줄, 꺾쇠 기호를 썼다")
    letters = re.findall(r"[^\W\d_]", what)
    if sum("가" <= ch <= "힣" for ch in letters) < 0.6 * len(letters):
        problems.append("한국어로 옮기지 않은 부분이 많다")
    if foreign := "".join(ch for ch in everything if _is_kana_or_hanja(ch) and ch not in source["name"]):
        problems.append(f"한자나 일본 글자를 썼다. 한글로 풀어 쓴다: {foreign[:20]}")
    told = " ".join([answer["tagline"], what, *reasons])
    if extra := sorted(n for n in numbers(told) - numbers(" ".join(source.values())) if len(n) > 1):
        problems.append(f"소개글에 없는 숫자를 썼다: {', '.join(extra)}")
    if not strict:
        return problems
    if len(answer["tagline"]) > 45:
        problems.append("tagline이 길다. 30자 이내로 쓴다")
    if len(what) > 900:
        problems.append("what이 너무 길다. 문단마다 3~5문장으로 줄인다")
    if re.search(r"다[.!?](?:\s|$)", everything):
        problems.append("'~다.'로 끝나는 문장이 있다. 모두 '~요.'로 끝낸다")
    if re.search(r"readme|리드미", everything, re.I):
        problems.append("readme라는 낱말을 썼다. 필요하면 '소개글'이라고 쓴다")
    if _COMMAND_RE.search(everything):
        problems.append("설치 명령어를 썼다. 무엇을 하는지 말로만 쓴다")
    if not all(_GUESS_RE.search(reason) for reason in reasons):
        problems.append("reasons는 '~인 것 같아요'처럼 추측하는 말로 끝낸다")
    return problems


# ── AI 부르기 ────────────────────────────────────────────────────────────
class OutOfService(RuntimeError):
    """AI를 더 부를 수 없는 상태. 메시지는 메일에 그대로 싣고, retry 면 나중에 다시 해 볼 만합니다."""

    def __init__(self, message: str, retry: bool):
        super().__init__(message)
        self.retry = retry


class NoAnswer(RuntimeError):
    """이 프로그램만 답을 받지 못한 경우(안전 규칙에 걸렸거나 형식이 깨진 답)."""


def quota_limits(detail: str) -> list[tuple[str, str]]:
    """Gemini가 한도를 넘었다고 답할 때(429) 적어 주는 한도. 예: [("하루", "20")]"""
    try:
        broken = [v for part in json.loads(detail)["error"]["details"] for v in part.get("violations", [])]
        return [("하루" if "PerDay" in v["quotaId"] else "분당", str(v.get("quotaValue", "?"))) for v in broken]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


class Gemini:
    """Google Gemini API 무료 등급. 모델마다 무료 한도가 따로라서 막히면 다음 모델로 넘어갑니다(글을 잘 쓰는 순서)."""

    URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
    MODELS = ("gemini-helium", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
    PAUSE, REST = 6, 60            # 초. 분당 호출 한도를 지키려고 띄우는 간격과 막힌 모델을 쉬게 하는 시간
    PATIENCE = 20                  # 초. 한 단계 낮은 모델을 쓰느니 이만큼은 더 기다립니다
    MAX_MISSES = 3                 # 연달아 이만큼 막힌 모델은 오늘 더 부르지 않습니다
    TIME_LIMIT = 75 * 60           # 초. 보통 30분 안팎. 넘으면 다음 실행에서 이어서 씁니다
    checks = True                  # 다 쓴 글을 원문과 한 번 더 맞춰 보게 할지

    def __init__(self, key: str, opener: Callable = urlopen, sleep: Callable = time.sleep, clock: Callable = time.monotonic):
        self.key, self.opener, self.sleep, self.clock = key, opener, sleep, clock
        self.ready = dict.fromkeys(self.MODELS, 0.0)   # 모델마다 다시 불러도 되는 시각
        self.next_call = 0.0                           # 어느 모델이든 다시 불러도 되는 시각
        self.misses: Counter = Counter()
        self.deadline = clock() + self.TIME_LIMIT
        self.seconds: dict[str, list[int]] = defaultdict(list)    # 어떤 모델이 답하거나 막히는 데 걸린 시간

    @property
    def record(self) -> dict[str, int]:
        return {what: len(times) for what, times in self.seconds.items()}

    def _note(self, what: str, began: float) -> None:
        self.seconds[what].append(round(self.clock() - began))

    def ask(self, prompt: str, data: dict, schema: dict) -> tuple[dict, str]:
        """정해진 형식(JSON)의 답과 답한 모델 이름을 돌려줍니다."""
        body = json.dumps({
            "systemInstruction": {"parts": [{"text": prompt}]},
            "contents": [{"role": "user", "parts": [{"text": json.dumps(data, ensure_ascii=False)}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema,
                                 "maxOutputTokens": 16384, "thinkingConfig": {"thinkingLevel": "low"}},
        }).encode()
        broken: list[str] = []     # 이번 질문에 깨진 답을 준 모델
        while self.ready:
            now = self.clock()
            if now > self.deadline:
                raise OutOfService("AI의 답을 기다리는 시간이 너무 길어졌어요.", retry=True)
            model = min(self.ready, key=lambda m: (m in broken, max(self.ready[m] - now, 0) + self.PATIENCE * self.MODELS.index(m)))
            self.sleep(max(self.ready[model] - now, self.next_call - now, 0))
            request = Request(self.URL.format(model), body, {"x-goog-api-key": self.key, "Content-Type": "application/json"})
            began = self.clock()
            self.next_call = began + self.PAUSE
            try:
                with self.opener(request, timeout=150) as resp:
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
        self.misses[model] += 1
        if gone or self.misses[model] >= self.MAX_MISSES:
            del self.ready[model]
        else:
            self.ready[model] = self.clock() + self.REST


class Claude:
    """Claude API(유료). ANTHROPIC_API_KEY 를 등록했을 때만 Gemini 대신 씁니다."""

    checks = False

    def __init__(self, key: str, model: str, effort: str, client=None):
        import anthropic  # 선택 의존성: ANTHROPIC_API_KEY 를 설정했을 때만 필요합니다.

        self._anthropic = anthropic
        self.client = client or anthropic.Anthropic(api_key=key, max_retries=3, timeout=180.0)
        self.model, self.effort = model, effort
        self.record: Counter = Counter()

    def ask(self, prompt: str, data: dict, schema: dict) -> tuple[dict, str]:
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
        self.trouble, self.retry = "", False   # AI를 쓸 수 없는 이유와, 나중에 다시 해 볼 만한지
        self.notes: list[str] = []             # 다시 쓰게 하거나 고치거나 뺀 기록
        saved = load_json(path)
        if saved.get("date") == self.today:
            self.saved = {name: Explanation(**item) for name, item in saved["programs"].items()}
        if backend is None:
            self.trouble = f"쉬운 설명을 쓰는 AI의 열쇠(GEMINI_API_KEY)가 아직 등록되지 않았어요. {secret_page()} 에서 등록해야 다음 메일에 쉬운 설명이 붙어요."

    def explain(self, full_name: str, description: str, readme: str) -> Optional[Explanation]:
        """설명을 돌려줍니다. 이 프로그램만 못 썼으면 None, AI를 못 쓰는 상태면 None 이고 trouble 에 이유가 남습니다."""
        if full_name in self.saved or self.trouble:
            return self.saved.get(full_name)
        source = {"name": full_name.split("/")[-1], "description": description, "readme": readme[:README_CHARS]}
        others = [item.situation for item in self.saved.values()]
        problems: list[str] = []
        try:
            for turn in range(TRIES):
                answer, model = self.backend.ask(WRITE, {**source, "others": others, "problems": problems}, WRITE_SCHEMA)
                answer = tidy(answer)
                if reason := answer.pop("harmful"):
                    self.note(f"{full_name} 소개하지 않음: {reason[:200]}")
                    return None
                strict = turn < TRIES - 1
                problems = problems_in(answer, source, strict)
                if not problems and self.backend.checks:
                    answer, problems = self.correct(answer, source)
                    problems += problems_in(answer, source, strict)
                if not problems:
                    self.saved[full_name] = Explanation(**answer, writer=model)
                    return self.saved[full_name]
                self.note(f"{full_name} 다시 씀: {' / '.join(problems)[:400]}")
        except (NoAnswer, KeyError, TypeError) as exc:
            self.note(f"{full_name} 답을 받지 못함: {type(exc).__name__} {exc}")
        except OutOfService as exc:
            self.trouble, self.retry = str(exc), exc.retry
            warn(f"AI를 쓸 수 없어 설명 쓰기를 멈춥니다: {exc}")
        finally:
            self.save()
        return None

    def correct(self, answer: dict, source: dict) -> tuple[dict, list[str]]:
        """원문과 맞춰 보게 하고, 짚어 준 문장만 고치고 빠뜨린 주의할 점을 덧붙입니다. (고친 글, 고치지 못한 문제)를 돌려줍니다."""
        verdict, _ = self.backend.ask(CHECK, {**source, "text": story(answer)}, CHECK_SCHEMA)
        left = []
        for item in verdict["wrong"]:
            sentence, reason, fixed = clean(item["sentence"]), clean(item["reason"]), clean(item["fixed"])
            if len(sentence) < 6 or sentence not in story(answer):
                continue                       # 글에 없는 문장을 짚은 것은 버립니다
            answer = replaced(answer, sentence, fixed)
            if sentence in story(answer):      # 두 칸에 걸친 문장이라 바꾸지 못했으면 다시 쓰게 합니다
                left.append(f"원문과 다르다: {sentence} ({reason})")
            else:
                self.note(f"{source['name']} 고침: {sentence} → {fixed or '(뺌)'} ({reason})")
        if caution := clean(verdict["caution"]):
            answer = {**answer, "what": [*answer["what"], caution]}
            self.note(f"{source['name']} 덧붙임: {caution}")
        return answer, left

    def note(self, text: str) -> None:
        log(f"  · {text}")
        self.notes.append(text)

    def save(self) -> None:
        save_json(self.path, {"date": self.today, "programs": {name: asdict(item) for name, item in self.saved.items()},
                              "notes": self.notes, "seconds": getattr(self.backend, "seconds", {})})
