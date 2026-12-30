# GitHub 인기 AI 에이전트 TOP 10 메일러

지난 7일 동안 GitHub에서 별(스타)을 새로 많이 받은 **AI 에이전트 10개**를 골라 **매일** 이메일로 보내는 자동화입니다. AI 에이전트는 부탁한 일을 스스로 여러 단계로 나눠 끝까지 해 주는 AI입니다. 에이전트마다 초등학생도 이해할 수 있는 설명, 쓰는 모습이 그려지는 예제, 사람들이 좋아하는 이유에 대한 추측을 함께 적습니다. GitHub Actions에서 동작하므로 PC를 켜 둘 필요가 없습니다.

## 한눈에 보기

| 항목 | 내용 |
| --- | --- |
| 보내는 때 | 매일 오전 3시 20분(KST) 이후. GitHub 사정으로 몇 시간 늦을 수 있습니다([실행 시각](#실행-시각)) |
| 고르는 대상 | AI 에이전트와 관련 도구의 공개 저장소, 지난 7일 동안 새로 받은 별이 많은 순 |
| 개수 | 정확히 10개. 한 번 소개한 것은 14일 동안 다시 싣지 않습니다 |
| 에이전트마다 | 한 줄 소개, 쉬운 설명, 예제(상황 → 쓰는 순서 → 결과), 인기 이유(추측), 공식 링크 |
| 설명을 쓰는 AI | Google Gemini 무료 등급(`GEMINI_API_KEY`) |
| 보내는 주소, 받는 주소 | `MAIL_FROM`(Gmail), `MAIL_TO`(여러 명이면 쉼표로 구분) |
| 비용 | 공개 저장소이면 무료 |

지금까지 보낸 내용은 [reports](reports/) 폴더에서 볼 수 있습니다.

## 동작 방식

```mermaid
flowchart TD
    A["매시간 깨어나기<br/>GitHub Actions 예약"] --> B{"오늘 리포트가<br/>이미 있나요?"}
    B -- 네 --> Z["바로 끝"]
    B -- 아니요 --> C["오전 3시 20분 전이면<br/>그때까지 기다리기"]
    C --> D["GitHub 검색<br/>AI 에이전트 검색어 13가지"]
    D --> E["별 세기<br/>7일 전 기록과 비교"]
    E --> F["거르기<br/>강좌, 목록, 포크, 이미 소개한 것 제외"]
    F --> G["AI가 README를 읽고<br/>쉬운 설명 쓰기"]
    G --> H{"점검<br/>숫자, 말투, 원문과 비교"}
    H -- 문제 있음 --> G
    H -- 통과 --> I["10개가 모이면<br/>리포트 저장"]
    I --> J["Gmail로 발송"]
```

1. **모으기:** GitHub 검색 API로 AI 에이전트 저장소를 모읍니다. 검색어 13가지마다 누적 별이 많은 순으로 100개씩 가져옵니다.
2. **별 세기:** 저장소마다 지난 7일 동안 새로 받은 별을 셉니다([별을 세는 방법](#별을-세는-방법)).
3. **설명 쓰기:** 만든 사람이 쓴 README를 AI가 읽고 쉬운 말로 풀어 씁니다. 다 쓴 글은 정해 둔 규칙과 원문에 맞춰 점검하고, 문제가 있으면 고쳐 쓰게 합니다.
4. **저장하고 보내기:** 정확히 10개가 모이면 `reports/날짜.md`로 저장한 뒤 메일을 보냅니다.

## 별을 세는 방법

GitHub은 "지난 7일 동안 받은 별"을 알려 주지 않습니다. 그래서 날마다 후보 전체의 별 수를 `data/stars/날짜.json`에 적어 두고, 7일 전 기록과 비교합니다.

| 경우 | 세는 방법 |
| --- | --- |
| 7일 안에 새로 생긴 저장소 | 누적 별 수를 그대로 씁니다 |
| 7일 전 기록이 있는 저장소 | 지금 별 수에서 그때 별 수를 뺍니다 |
| 7일 전 기록이 없고 다른 날의 기록만 있는 저장소 | 그동안 늘어난 별을 7일 기준으로 환산하고, 메일에 `약`이라고 표시합니다. 12시간~14일 전 기록만 씁니다 |
| 기록이 없는 저장소 | 그날은 순위에서 빼고, 별 수를 적어 둔 뒤 다음 날부터 셉니다 |

기록이 하나도 없는 첫 실행에서는 별 수만 저장하고 메일을 보내지 않습니다. 12시간 뒤 실행부터 메일이 옵니다. 기록은 14일이 지나면 지웁니다.

## 저장소 구조

```text
github-weekly-ai-agents/
├── .github/workflows/weekly-ai-agents.yml   # 언제, 어떤 순서로 실행할지
├── scripts/
│   ├── weekly_ai_agents.py                  # 후보를 모으고 별을 세고 거르기
│   ├── github_api.py                        # GitHub에서 저장소 정보와 README 가져오기
│   ├── explain.py                           # AI에게 쉬운 설명을 받아 점검하기
│   ├── digest.py                            # 10개를 고르고 메일을 만들어 보내기
│   ├── common.py                            # 여러 파일이 함께 쓰는 작은 도구
│   └── gate.py                              # 지금 보낼 차례인지 판단
├── prompts/                                 # AI에게 주는 부탁글. 말투와 분량은 여기서 고칩니다
├── tests/                                   # 단위 테스트 (인터넷 없이 실행)
├── data/
│   ├── stars/                               # 날마다 적어 둔 별 수 (자동 저장)
│   ├── introduced.json                      # 언제 무엇을 소개했는지 (자동 저장)
│   ├── explanations.json                    # 오늘 쓴 설명과 고친 기록 (자동 저장)
│   └── run-now.txt                          # 고쳐서 올리면 바로 실행
├── reports/                                 # 매일 저장되는 리포트
├── .env.example                             # 내 PC에서 실행할 때 쓰는 설정 예시
└── requirements.txt                         # Claude API를 쓸 때만 필요한 패키지
```

파일 이름의 `weekly`는 일주일에 한 번 보내던 때의 이름입니다. 지금은 매일 보냅니다. `scripts/weekly_ai_agents.py`와 `tests/test_weekly_ai_agents.py`를 뺀 나머지 `scripts`, `prompts`, `tests` 파일은 [github-weekly-trends](https://github.com/roy888682/github-weekly-trends)와 똑같으니, 한쪽을 고치면 다른 쪽에도 복사하세요.

## 설정 가이드

### 1단계. Gmail 앱 비밀번호 만들기

Gmail은 일반 비밀번호로 프로그램이 로그인하는 것을 막기 때문에 **앱 비밀번호**가 필요합니다. 다른 메일러에서 쓰던 앱 비밀번호가 있다면 그대로 써도 됩니다.

1. 메일을 보낼 Gmail 계정으로 로그인하고 [Google 계정 보안 설정](https://myaccount.google.com/security)에서 **2단계 인증**을 켭니다.
2. [앱 비밀번호](https://myaccount.google.com/apppasswords) 화면에서 앱 이름(예: `github-mail`)을 적고 **만들기**를 누릅니다.
3. 화면에 나온 16자리 비밀번호를 복사합니다. 창을 닫으면 다시 볼 수 없습니다.

### 2단계. Gemini 열쇠 만들기 (무료)

쉬운 설명은 Google의 AI인 Gemini가 씁니다.

1. [Google AI Studio의 API 키 화면](https://aistudio.google.com/apikey)에 Google 계정으로 로그인합니다.
2. **API 키 만들기**를 누르고, 나온 열쇠를 복사합니다.

결제 수단을 연결하지 않은 무료 등급으로 충분합니다. 무료 등급에서는 보낸 내용이 Google의 서비스 개선에 쓰일 수 있는데, 이 메일러가 보내는 것은 누구나 볼 수 있는 저장소 소개글뿐입니다.

### 3단계. 저장소 만들고 파일 올리기

1. [새 저장소 만들기](https://github.com/new)에서 이름을 적고 **Create repository**를 누릅니다. 메일 주소와 비밀번호는 Secrets에만 들어가므로 Public으로 만들어도 드러나지 않습니다.
2. **uploading an existing file**을 누르고 이 폴더의 파일을 **모두** 끌어다 놓은 뒤 **Commit changes**를 누릅니다.
3. 저장소에 `.github/workflows/weekly-ai-agents.yml`이 보이는지 확인합니다. 이 파일이 없으면 자동 실행이 되지 않습니다.

### 4단계. Secrets 등록

저장소의 **Settings → Secrets and variables → Actions → New repository secret**에서 하나씩 등록합니다.

| 이름 | 값 | 필수 |
| --- | --- | --- |
| `MAIL_FROM` | 보내는 Gmail 주소(1단계의 계정) | 예 |
| `MAIL_TO` | 받는 주소. 여러 명이면 `a@example.com,b@example.com` | 예 |
| `GMAIL_APP_PASSWORD` | 1단계의 16자리 앱 비밀번호(공백이 있어도 됩니다) | 예 |
| `GEMINI_API_KEY` | 2단계의 열쇠. 없으면 쉬운 설명 대신 원문 소개가 실립니다 | 예 |
| `ANTHROPIC_API_KEY` | Claude API 키(유료). 등록하면 Gemini 대신 Claude가 씁니다 | 아니요 |

### 5단계. 시험해 보기

1. **Actions** 탭에서 **Daily AI Agents**를 고르고 **Run workflow**를 누릅니다.
2. `메일을 보내지 않고 결과만 만들기`를 체크하고 실행하면 메일 없이 `reports/test.md`만 만들어집니다.
3. 내용이 괜찮으면 체크하지 않고 다시 실행합니다. AI가 설명을 다 쓰면 메일이 옵니다(보통 30분 안팎). 받은편지함에 없으면 스팸함도 확인하세요.

이후로는 매일 자동으로 옵니다.

## 실행 시각

GitHub의 예약 실행은 정해 둔 시각보다 몇 시간씩 늦게 시작되거나 건너뛰는 일이 잦습니다. 그래서 하루 한 번만 예약하지 않고 매시간 깨어나 보낼 차례인지 확인합니다.

- 자정부터 오전 3시 20분 사이에 깨어나면 그때까지 기다렸다가 시작합니다.
- 오전 3시 20분이 지나 깨어났고 오늘 리포트가 없으면 바로 시작합니다.
- 오늘 리포트가 이미 있으면 아무것도 하지 않습니다.

GitHub이 밤사이 한 번도 깨우지 않은 날은 메일이 아침이나 낮에 올 수 있습니다. 3시가 아니라 3시 20분인 이유는 3시에 시작하는 신규 프로그램 메일러와 Gemini 무료 한도를 한꺼번에 쓰지 않기 위해서입니다.

## 바로 실행하기

방법은 두 가지입니다.

- **Actions** 탭에서 **Run workflow**를 누릅니다.
- `data/run-now.txt`의 내용을 고쳐 커밋합니다. `발송`이라고 적으면 오늘 메일을 만들어 보내고(이미 보냈어도 다시 보냅니다), `시험`이라고 적으면 메일 없이 `reports/test.md`만 만듭니다. 같은 낱말로 다시 실행하려면 뒤에 숫자를 붙여 내용을 바꾸면 됩니다(예: `발송 2`).

## 고르는 기준

| 항목 | 규칙 |
| --- | --- |
| 후보 | 지난 8일 안에 업데이트된 AI 에이전트 저장소와 최근 30일 안에 생긴 에이전트 저장소. 누적 별 50개 이상 |
| AI 에이전트 판별 | `ai-agents`, `agentic-ai`, `coding-agent` 같은 토픽이 있거나, 이름과 설명에 "AI agent" 같은 표현이 있는 저장소 |
| 순서 | 지난 7일 동안 새로 받은 별이 많은 순(같으면 누적 별 순) |
| 제외 | 포크, 보관된 저장소, 코드가 없는 저장소, 강좌·`awesome` 목록·프롬프트 모음, 설명과 README를 합쳐 200자가 안 되는 저장소 |
| 반복 방지 | 최근 14일 안에 소개한 저장소는 빼고, 그 자리는 다음 순위가 채웁니다 |
| 같은 사람 | 한 계정의 저장소는 하루 최대 2개 |

별 수는 부풀려질 수 있고, 갑자기 뜬 저장소가 악성 프로그램인 경우도 있습니다. 자동으로 고른 목록이라 안전한지까지는 확인하지 못하므로 메일 아래에 주의 문구를 넣습니다.

## 설명을 쓰는 방식

- **재료:** 저장소의 짧은 설명과 README(최대 2만 자)만 AI에게 줍니다. 이름, 링크, 별 수, 날짜는 AI를 거치지 않고 GitHub 자료를 그대로 씁니다.
- **점검:** 분량, 말투, 설명과 예제와 이유가 모두 있는지, 원문에 없는 숫자를 쓰지 않았는지, 예제가 서로 닮지 않았는지 코드로 확인합니다. 어긋난 글은 다시 쓰게 하고, 세 번 안에 통과하지 못한 것은 빼고 다음 순위를 넣습니다. 10개가 모이면 5개씩 묶어 AI에게 원문과 한 번 더 맞춰 보게 해서 다른 문장만 바로잡고, 빠뜨린 주의할 점을 덧붙입니다. 해킹이나 불법 복제처럼 남에게 피해를 주는 용도라고 AI가 판단한 것도 싣지 않습니다.
- **모델:** `gemini-4-hydrogen`부터 글을 잘 쓰는 순서로 여섯 모델을 준비해 두었습니다. 앞의 네 모델은 무료 한도가 적어서 한 번 실행에 쓰는 횟수를 정해 두었고, 모두 막히면 한도가 넉넉한 뒤의 두 모델이 이어서 씁니다. 어떤 모델이 몇 번 답했고 어떤 문장을 고쳤는지는 `data/explanations.json`의 `seconds`와 `notes`에 남습니다.
- **AI가 막힌 날:** 낮 12시 전이면 메일을 미루고 다음에 깨어났을 때 이어서 씁니다. 12시가 지나면 쓰지 못한 에이전트에는 원문 소개를 싣고, 메일 위쪽에 이유를 적어 보냅니다.
- **예제와 인기 이유:** 예제에 나오는 사람과 상황은 이해를 돕기 위해 지어낸 것이고, 인기 이유는 추측입니다. 점검을 거쳐도 AI가 잘못 쓴 내용이 남을 수 있으니 중요한 내용은 공식 링크에서 확인하세요.
- **Claude를 쓸 때:** `ANTHROPIC_API_KEY`를 등록하면 `claude-opus-5-5`가 씁니다. 메일 한 통에 1달러 안팎, 매일 보내면 한 달에 30달러 정도로 추정합니다.

## 환경 변수

| 이름 | 기본값 | 설명 |
| --- | --- | --- |
| `MAIL_FROM`, `MAIL_TO` | 없음 | 보내는 주소와 받는 주소(필수) |
| `SMTP_PASSWORD` | 없음 | Gmail 앱 비밀번호(필수). Actions에서는 `GMAIL_APP_PASSWORD` Secret이 들어갑니다 |
| `SMTP_HOST`, `SMTP_PORT` | `smtp.gmail.com`, `465` | 다른 메일 서버를 쓸 때 바꿉니다. 465가 아니면 STARTTLS로 연결합니다 |
| `SMTP_USERNAME` | `MAIL_FROM` 값 | 로그인 아이디가 보내는 주소와 다를 때 |
| `GEMINI_API_KEY` | 없음 | 쉬운 설명을 쓰는 AI |
| `ANTHROPIC_API_KEY` | 없음 | 있으면 Gemini 대신 Claude 사용 |
| `ANTHROPIC_MODEL`, `ANTHROPIC_EFFORT` | `claude-opus-5-5`, `medium` | Claude 모델과 추론 강도 |
| `GITHUB_TOKEN` | Actions가 자동 제공 | GitHub API 한도를 늘립니다. 내 PC에서는 없어도 됩니다 |
| `MIN_STARS` | `50` | 후보로 삼을 최소 누적 별 수 |
| `MAX_PER_OWNER` | `2` | 한 계정의 저장소 최대 개수(`0`이면 제한 없음) |
| `REQUIRE_LANGUAGE` | `true` | 코드가 있는 저장소만 고르기 |
| `EXCLUDE_KEYWORDS` | 없음 | 이름이나 설명에 들어 있으면 뺄 낱말, 쉼표로 구분(예: `crypto,trading`) |
| `REPORT_DIR` | `reports` | 리포트 저장 폴더 |

Actions에서 값을 바꾸려면 `weekly-ai-agents.yml`의 `AI 에이전트 10개를 고르고 쉬운 설명 쓰기` 단계에 있는 `env:`에 추가합니다.

## 내 PC에서 실행하기

Python 3.11 이상이 필요합니다. 추가 패키지는 Claude를 쓸 때만 설치합니다.

```powershell
copy .env.example .env                         # 메모장으로 열어 값을 채웁니다
python -m unittest discover -s tests           # 단위 테스트
python scripts/weekly_ai_agents.py --dry-run   # 메일 없이 reports/test.md 만들기
python scripts/weekly_ai_agents.py             # 만들어서 바로 보내기
```

## 문제 해결

| 증상 | 확인할 것 |
| --- | --- |
| 메일에 쉬운 설명 대신 원문 소개가 있음 | 메일 위쪽 노란 상자에 적힌 이유. `GEMINI_API_KEY`가 없거나 틀렸으면 다시 등록합니다 |
| `Gmail 로그인에 실패했습니다` | 보내는 계정의 2단계 인증, `GMAIL_APP_PASSWORD`가 앱 비밀번호인지 |
| `메일 발송에 필요한 설정이 없습니다` | Secret 이름의 오타 |
| `비교할 기록이 아직 없습니다` | 첫 실행이면 정상입니다. 12시간 뒤 실행부터 메일이 옵니다 |
| `고른 저장소가 N개입니다` | `EXCLUDE_KEYWORDS`, `MAX_PER_OWNER`, `MIN_STARS`가 너무 엄격하지 않은지 |
| 리포트는 저장됐는데 메일이 안 옴 | 스팸함. Actions에서 `메일 발송` 단계가 실패했으면 **Run workflow**로 다시 보냅니다 |
| 며칠째 실행 기록이 없음 | Actions 탭에 **Enable workflow** 단추가 보이면 누릅니다. 공개 저장소는 60일 동안 활동이 없으면 예약이 꺼집니다 |

## 바꾸고 싶을 때

- **보내는 시각:** `weekly-ai-agents.yml`의 `START`와 `scripts/digest.py`의 `SCHEDULE_LABEL`(메일 아래쪽 안내 문구)을 함께 바꿉니다. 한국 시간 기준입니다.
- **다시 소개하지 않는 기간:** `scripts/digest.py`의 `REPEAT_DAYS`.
- **AI 에이전트의 범위:** `scripts/weekly_ai_agents.py`의 `CANDIDATE_QUERIES`(검색어)와 `AGENT_TOPICS`(판별 토픽).
- **설명의 말투와 분량:** `prompts/write.md`(AI에게 주는 부탁글)와 `prompts/sample.json`(본보기 답). 점검 규칙은 `scripts/explain.py`의 `problems_in`에 있습니다.
- **AI 모델의 순서와 횟수:** `scripts/explain.py`의 `Gemini.MODELS`.
