# GitHub 주간 인기 AI 에이전트 TOP 10 메일러

매주 **수요일 오전 3시(KST)**, GitHub에서 지난 7일 동안 스타를 가장 많이 받은 **AI 에이전트 저장소 10개**를 골라 이메일로 보내는 자동화입니다. 새로 생긴 저장소뿐 아니라 기존 프로젝트가 한 주 동안 급상승한 경우도 잡아내므로, AI 에이전트 생태계의 주간 흐름을 한눈에 볼 수 있습니다. GitHub Actions에서 동작하므로 PC나 서버를 켜 둘 필요가 없습니다.

## 한눈에 보기

| 항목 | 내용 |
| --- | --- |
| 실행 시각 | 매주 수요일 03:00 KST — `cron: '0 3 * * 3'` + `timezone: 'Asia/Seoul'` |
| 선정 대상 | AI 에이전트 관련 공개 저장소 (토픽·키워드 검색 13가지로 수집) |
| 순위 기준 | 지난 7일 동안 새로 받은 GitHub 스타 수 |
| 발송 개수 | 정확히 10개 (10개를 채우지 못하면 메일을 보내지 않음. 첫 실행이라 비교 기록이 없으면 기록만 저장하고 정상 종료, 그 밖에는 실행 실패 처리) |
| 항목 구성 | AI 에이전트 이름 · 30~50단어 소개 · 공식 링크(GitHub 저장소 URL, 홈페이지가 있으면 함께 표기) |
| 발신 주소 | `MAIL_FROM` Secret에 등록한 Gmail 주소 (Gmail SMTP + 앱 비밀번호) |
| 수신 주소 | `MAIL_TO` Secret에 등록한 주소 (여러 명이면 쉼표로 구분) |
| 비용 | GitHub Actions 무료 한도 안에서 동작 (1회 수 분). Claude 요약은 선택 기능 |

## 동작 방식

```mermaid
flowchart TD
    A["매주 수요일 03:00 KST<br/>GitHub Actions 스케줄"] --> B["후보 검색<br/>AI 에이전트 토픽·키워드 13가지"]
    B --> C["선별<br/>포크 · 보관 · 강좌/목록 저장소 제외"]
    C --> D["지난 7일 스타 집계<br/>신규 저장소 · 지난 기록 비교"]
    D --> E["주간 스타 순 TOP 10<br/>30~50단어 소개문 작성"]
    E --> F{"검증<br/>정확히 10개 · 소개 · 링크"}
    F -- 통과 --> G["Gmail SMTP로 발송"]
    F -- "비교 기록이 없어 10개 미만 (첫 실행)" --> J["스타 기록만 저장<br/>메일 없이 정상 종료"]
    F -- "그 밖의 실패" --> H["발송 중단<br/>실행 실패 알림"]
    G --> I["reports/ · data/ 커밋"]
    J --> I
```

1. **후보 검색** — GitHub 검색 API로 이번 주에 업데이트된 AI 에이전트 저장소를 모읍니다. 검색어는 `topic:ai-agents`, `topic:ai-agent`, `topic:agentic-ai`, `topic:llm-agent`, `topic:autonomous-agents`, `topic:multi-agent`, `topic:agent-framework`, `topic:coding-agent`, `topic:agents`, `"ai agent"`, `"ai agents"`, `agentic`, 그리고 최근 30일 안에 생긴 `agent` 저장소입니다. 검색어마다 누적 스타 순 상위 100개를 가져옵니다.
2. **선별** — 토픽이나 이름·설명에 AI 에이전트 신호가 있는 저장소만 남기고, 포크·보관 저장소, 코드가 없는 문서 저장소, 강좌·튜토리얼·`awesome` 목록 같은 자료 모음을 뺍니다.
3. **주간 스타 집계** — 아래 [주간 스타 집계 방법](#주간-스타-집계-방법)대로 저장소마다 지난 7일 동안 받은 스타를 구합니다.
4. **선정·소개문** — 주간 스타 순으로 위에서부터 10개를 고르고(같은 소유자는 최대 2개), 저장소 설명·README·통계로 30~50단어 소개문을 만듭니다. `ANTHROPIC_API_KEY`를 등록하면 Claude가 README를 읽고 한국어로 요약합니다.
5. **검증·발송·보관** — 정확히 10개인지, 모든 항목에 이름·30~50단어 소개·`https://github.com/…` 링크가 있는지 확인한 뒤 HTML과 텍스트(마크다운) 메일을 보냅니다. 리포트는 `reports/`, 스타 기록은 `data/`에 커밋됩니다.

## 주간 스타 집계 방법

GitHub에는 "이번 주에 받은 스타 수"를 바로 알려 주는 API가 없어서, 저장소마다 아래 방법 중 하나로 셉니다.

| 경우 | 계산 방법 | 정확도 |
| --- | --- | --- |
| 이번 주에 새로 생긴 저장소 | 누적 스타 = 이번 주 스타 | 정확 |
| 지난 실행 기록(12시간~14일 전)이 있는 저장소 | (지금 누적 스타 − 기록 당시 누적 스타)를 7일 기준으로 환산 | 기록이 7일 전이면 정확, 아니면 '추정' 표시 |
| 기록이 없는 저장소 — GitHub Actions 실행 | Actions 기본 토큰(`GITHUB_TOKEN`)은 다른 사람 저장소의 스타 목록을 읽을 수 없어 이번 회차에서 제외 | 다음 실행부터 기록 비교로 포함 |
| 기록이 없는 저장소 — 개인 토큰으로 로컬 실행 | GitHub 스타 목록을 최근 것부터 읽어 기간 안의 스타를 셈 (누적 4만 개 이하, 최대 500곳) | 정확 (주간 3,000개 초과분은 추정) |

- 매 실행(메일 발송이 실패한 경우 포함)마다 후보 전체의 누적 스타를 `data/star-snapshot.json`에 기록하고 커밋합니다. 다음 주에는 이 기록과 비교합니다.
- 6일이 안 된 기록은 덮어쓰지 않습니다. 그래서 주중에 수동으로 다시 실행해도 다음 정기 실행은 약 7일 전 기록과 비교합니다.
- **첫 실행은 기록만 저장합니다.** 비교할 기록이 없으면 이번 주에 새로 생긴 저장소만 셀 수 있어 10개를 채우지 못합니다. 이때는 실행을 실패로 끝내지 않고 스타 기록만 저장합니다. 실행 화면의 **Summary**에 "스타 기록만 저장했습니다"와 메일 발송이 시작되는 시각(저장 12시간 뒤)이 표시되고, 그 이후 실행(정기 또는 수동)부터 10개가 발송됩니다.
- 이런 한계가 있는 회차에는 메일 머리말의 **참고** 줄에 그 내용이 표시됩니다.
- `dry_run` 실행은 기록을 남기지 않습니다.

## 저장소 구조

```text
github-weekly-ai-agents/
├── .github/
│   └── workflows/
│       └── weekly-ai-agents.yml  # 스케줄(매주 수요일 03:00 KST)과 실행 단계
├── scripts/
│   └── weekly_ai_agents.py       # 검색 → 선별 → 주간 스타 집계 → 소개문 → 검증 → 발송
├── tests/
│   └── test_weekly_ai_agents.py  # 단위 테스트 61개 (네트워크 불필요)
├── reports/                      # 매주 자동 커밋되는 리포트 (첫 실행 때 생성)
├── data/                         # 다음 주 비교용 누적 스타 기록 (첫 실행 때 생성)
├── .env.example                  # 로컬 실행용 설정 예시
├── .gitignore
└── requirements.txt              # anthropic (Claude 요약 선택 기능용)
```

## 설정 가이드

### 1단계. Gmail 앱 비밀번호 만들기

Gmail은 일반 비밀번호로 SMTP 로그인을 허용하지 않으므로 발신 계정의 **앱 비밀번호**가 필요합니다. 다른 메일러에서 쓰던 앱 비밀번호가 있다면 그대로 써도 되고, 새로 만들어도 됩니다.

1. 메일을 보낼 Gmail 계정으로 로그인한 뒤 [Google 계정 보안 설정](https://myaccount.google.com/security)에서 **2단계 인증**을 켭니다.
2. [앱 비밀번호](https://myaccount.google.com/apppasswords) 페이지에서 앱 이름(예: `github-weekly-ai-agents`)을 입력하고 **만들기**를 누릅니다.
3. 표시된 16자리 비밀번호를 복사해 둡니다. 창을 닫으면 다시 볼 수 없습니다.

### 2단계. GitHub 저장소 만들기

1. [새 저장소 만들기](https://github.com/new) 화면에서 저장소 이름을 `github-weekly-ai-agents`로 입력합니다.
2. 공개 범위를 고릅니다. 메일 주소와 비밀번호는 어느 쪽이든 Secrets에만 저장되어 저장소에 드러나지 않습니다.
   - **Public**: Actions 실행 시간이 무료이고, 매주 쌓이는 리포트를 누구나 볼 수 있습니다. 공개 저장소는 60일 동안 활동이 없으면 스케줄이 멈출 수 있는데, 이 워크플로는 매주 커밋해 활동을 이어 갑니다.
   - **Private**: 리포트를 비공개로 둡니다. 무료 플랜 한도(월 2,000분)로 충분합니다.
3. README·.gitignore 추가 옵션은 체크하지 않고 **Create repository**를 누릅니다.

### 3단계. 파일 올리기

**방법 A — 웹 브라우저 (설치 불필요)**

1. 새 저장소 첫 화면에서 **uploading an existing file** 링크를 누릅니다.
2. 이 폴더(`github-weekly-ai-agents`) 안의 파일과 폴더를 **모두** 끌어다 놓습니다. `.github` 폴더가 빠지면 자동 실행이 되지 않습니다.
3. **Commit changes**를 누르고, 저장소에 `.github/workflows/weekly-ai-agents.yml`이 보이는지 확인합니다.

**방법 B — Git 명령어**

```bash
cd github-weekly-ai-agents
git init -b main
git add .
git commit -m "Add weekly AI agents mailer"
git remote add origin https://github.com/<사용자명>/github-weekly-ai-agents.git
git push -u origin main
```

### 4단계. Actions Secrets 등록

저장소의 **Settings → Secrets and variables → Actions → New repository secret**에서 아래 값을 등록합니다.

| Secret 이름 | 값 | 필수 여부 |
| --- | --- | --- |
| `MAIL_FROM` | 보내는 Gmail 주소 (1단계에서 앱 비밀번호를 만든 계정) | 필수 |
| `MAIL_TO` | 받는 사람 이메일 주소. 여러 명이면 `a@example.com,b@example.com`처럼 쉼표로 구분 | 필수 |
| `GMAIL_APP_PASSWORD` | 16자리 앱 비밀번호 (공백이 섞여 있어도 자동 제거) | 필수 |
| `ANTHROPIC_API_KEY` | Claude API 키. 등록하면 Claude가 README를 읽고 한국어 소개문을 작성 | 선택 |

`GITHUB_TOKEN`은 Actions가 자동으로 만들어 주므로 따로 등록하지 않습니다.

### 5단계. 첫 실행

1. 저장소의 **Actions** 탭에서 **Weekly AI Agents** 워크플로를 선택하고 **Run workflow**를 누릅니다.
2. (선택) 먼저 `dry_run`을 체크하고 실행해 보면, 메일을 보내지 않고 실행 화면의 **Summary**에서 결과만 확인할 수 있습니다.
3. `dry_run` 체크를 끄고 한 번 실행합니다. 이 실행이 비교 기준이 될 **첫 스타 기록**을 `data/`에 남깁니다. 처음에는 비교할 기록이 없으므로 메일 없이 기록만 저장하고 끝나는 것이 정상입니다(실행 결과는 초록색 ✓, Summary에 "스타 기록만 저장했습니다").
4. Summary에 적힌 시각(첫 실행 12시간 뒤) 이후에 다시 **Run workflow**를 누르거나 다음 수요일 정기 실행을 기다리면 메일이 옵니다. 받은편지함에 없으면 스팸함도 확인하세요.

### 6단계. 자동 실행 확인

- 워크플로 파일이 **기본 브랜치**(`main`)에 있으면 다음 수요일 03:00(KST)부터 자동으로 실행됩니다.
- 실행 기록은 **Actions** 탭, 주간 리포트는 `reports/` 폴더, 스타 기록은 `data/` 폴더에서 볼 수 있습니다.

## 스케줄 설정

`.github/workflows/weekly-ai-agents.yml`의 스케줄 부분입니다.

```yaml
on:
  schedule:
    # 분 시 일 월 요일 → 매주 수요일(3) 03:00  (바꾸면 scripts/weekly_ai_agents.py 의 SCHEDULE_LABEL 도 함께 수정)
    - cron: '0 3 * * 3'
      timezone: 'Asia/Seoul'   # 한국 표준시(KST) 기준. 생략하면 UTC로 해석됩니다.
  workflow_dispatch:           # Actions 탭의 'Run workflow' 버튼으로 수동 실행(테스트용)
```

| 필드 | 값 | 의미 |
| --- | --- | --- |
| 분 | `0` | 정각 |
| 시 | `3` | 오전 3시 |
| 일 | `*` | 매일 |
| 월 | `*` | 매월 |
| 요일 | `3` | 수요일 (0 = 일요일) |
| `timezone` | `Asia/Seoul` | 위 시각을 한국 표준시(UTC+9)로 해석 |

알아 둘 점:

- `timezone` 키는 2026년 3월 GitHub Actions에 추가된 기능입니다. 지원하지 않는 환경에서는 `timezone` 줄을 지우고 UTC로 환산한 `cron: '0 18 * * 2'`(화요일 18:00 UTC = 수요일 03:00 KST)를 쓰세요.
- GitHub Actions 스케줄은 매시 정각처럼 실행이 몰리는 시간대에 수 분에서 수십 분 늦게 시작될 수 있습니다.
- 공개 저장소는 60일 동안 활동이 없으면 스케줄이 자동으로 꺼집니다. 꺼졌다면 Actions 탭에서 **Enable workflow**를 누르면 됩니다.

## 이메일 내용

- **제목:** `[GitHub AI 에이전트 주간 트렌드] 2026-12-02 인기 AI 에이전트 TOP 10`
- **본문:** HTML(메일 앱에 보이는 카드형 본문)과 텍스트(마크다운) 두 형식을 함께 보냅니다.
- **머리말:** 집계 기간, 선정 기준, 소개문 작성 방식, 그리고 집계에 한계가 있는 회차의 참고 사항

항목 하나는 아래 형식입니다(실제 값은 매주 `reports/` 폴더의 리포트에서 볼 수 있습니다).

```text
## 1. agent-name

`owner/agent-name` · 이번 주 ★ +1,234 · 누적 ★ 56,789 · Python · 신규 공개 2026-11-28 · 토픽: ai-agents, llm

(30~50단어 한국어 소개문)

- 공식 링크: <https://github.com/owner/agent-name>
```

- `신규 공개`는 집계 기간에 처음 공개된 저장소에만, `(추정)`은 비율로 환산한 주간 스타에만 붙습니다.
- 메일 하단에는 "스타 수 기준 자동 선정이며 안전성을 보증하지 않으니 내려받기 전에 출처를 확인하라"는 안내가 들어갑니다.

## 선정 기준과 품질 장치

| 단계 | 규칙 |
| --- | --- |
| 후보 | 이번 주에 업데이트된 AI 에이전트 관련 공개 저장소(누적 스타 50개 이상), 최근 30일 안에 생긴 에이전트 저장소 |
| AI 에이전트 판별 | `ai-agents`·`agentic-ai`·`llm-agent`·`coding-agent` 같은 토픽, 또는 `agents` 토픽 + AI 관련 토픽, 또는 이름·설명의 "AI/LLM agent" 표현 |
| 제외 | 포크, 보관 저장소, 코드 언어가 검출되지 않은 저장소, 강좌·튜토리얼·`awesome`·큐레이션 목록·프롬프트 모음 |
| 순위 | 지난 7일 동안 받은 스타 수 내림차순 (같으면 누적 스타) |
| 다양성 | 같은 소유자(계정·조직)의 저장소는 최대 2개 (`MAX_PER_OWNER`) |
| 검증 | 정확히 10개, 이름·30~50단어 소개·`https://github.com/…` 링크·주간 스타 존재, 중복 없음. 하나라도 어긋나면 발송하지 않음 |

**단어 수 기준:** 띄어쓰기로 구분된 어절을 1단어로 셉니다. 기호만 있는 토큰(—, ★ 등)은 세지 않고, 띄어쓰기가 없는 한자·가나는 2글자를 1단어로 셉니다.

## 소개문 생성 방식

| 방식 | 사용 조건 | 특징 |
| --- | --- | --- |
| 템플릿 (기본) | 항상 사용 가능 | 언어·주간/누적 스타·저장소 설명·README 첫 문단으로 30~50단어 문단을 구성합니다. 외부 API와 비용이 없고, 원문 설명은 영어 그대로 인용됩니다. |
| Claude 요약 (선택) | `ANTHROPIC_API_KEY` Secret 등록 | Claude(`claude-opus-5-5`)가 README를 읽고 어떤 일을 하는 에이전트인지, 특징과 쓸모를 한국어 2~3문장으로 요약합니다. |

Claude 요약은 결과가 30~50단어를 벗어나면 한 번 더 요청하고, 그래도 맞지 않거나 오류가 나면 해당 항목만 템플릿으로 대체합니다. 요청에는 서버 측 대체 모델 옵션(`fallbacks: "default"`)을 켜 두었고, README는 분석 대상 데이터로만 다루도록 지시합니다. Claude Opus 5.5 요금(100만 토큰당 입력 $4 / 출력 $20) 기준으로 주당 0.5달러 안팎으로 추정됩니다.

## 환경 변수

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `MAIL_FROM` | 없음 | 보내는 Gmail 주소 (필수) |
| `MAIL_TO` | 없음 | 받는 주소, 쉼표로 여러 개 지정 가능 (필수) |
| `SMTP_PASSWORD` | 없음 | Gmail 앱 비밀번호 (필수). Actions에서는 `GMAIL_APP_PASSWORD` Secret과 연결됨 |
| `SMTP_HOST` | `smtp.gmail.com` | 다른 SMTP 서버를 쓸 때 변경 |
| `SMTP_PORT` | `465` | 465는 SSL, 그 밖의 포트(예: 587)는 STARTTLS |
| `SMTP_USERNAME` | `MAIL_FROM` 값 | SMTP 로그인 아이디가 발신 주소와 다를 때 지정 |
| `GITHUB_TOKEN` | Actions 자동 제공 | GitHub API 인증(검색·README). 로컬에서 개인 토큰을 지정하면 기록이 없는 저장소의 스타 목록도 읽음 |
| `ANTHROPIC_API_KEY` | 없음 | 설정하면 Claude 요약 사용 |
| `ANTHROPIC_MODEL` | `claude-opus-5-5` | Claude 모델 |
| `ANTHROPIC_EFFORT` | `medium` | 추론 강도 (`low`, `medium`, `high`, `xhigh`, `max`) |
| `MAX_PER_OWNER` | `2` | 같은 소유자 저장소 최대 개수 (`0`이면 제한 없음) |
| `MIN_STARS` | `50` | 후보로 삼을 최소 누적 스타 |
| `MAX_STAR_LOOKUPS` | `500` | 기록이 없어 스타 목록을 직접 읽을 저장소 수 상한 (개인 토큰으로 로컬 실행할 때만 해당) |
| `REQUIRE_LANGUAGE` | `true` | 코드 언어가 검출된 저장소만 포함 |
| `EXCLUDE_KEYWORDS` | 없음 | 이름·설명에 포함되면 제외할 단어, 쉼표로 구분 (예: `crypto,trading`) |
| `DRY_RUN` | `false` | `true`면 메일을 보내지 않고 리포트만 생성(스타 기록도 남기지 않음) |
| `REPORT_DIR` | `reports` | 리포트 저장 폴더 |

Actions에서 값을 바꾸려면 워크플로의 발송 단계 `env:` 블록에 추가합니다.

```yaml
      - name: Rank weekly AI agents and send email
        env:
          # ...기존 값은 그대로 두고 아래처럼 추가...
          EXCLUDE_KEYWORDS: 'crypto,trading'
          MAX_PER_OWNER: '1'
```

## 로컬 실행과 외부 스케줄러 (선택)

GitHub Actions 대신 PC나 서버에서 직접 실행할 수도 있습니다. Python 3.10 이상과 GitHub 토큰이 필요합니다. 스타 목록 API는 로그인이 필요하므로, [GitHub 토큰 설정](https://github.com/settings/tokens)에서 권한(scope)을 하나도 고르지 않은 classic 토큰을 만들어 `.env`의 `GITHUB_TOKEN`에 넣으세요.

```powershell
cd github-weekly-ai-agents
copy .env.example .env                        # 메모장으로 열어 GITHUB_TOKEN, MAIL_FROM, MAIL_TO, SMTP_PASSWORD 입력
python -m unittest discover -s tests          # 단위 테스트
python scripts/weekly_ai_agents.py --dry-run  # 메일 없이 reports/ 에 결과만 생성
python scripts/weekly_ai_agents.py            # 실제 발송 (data/ 에 스타 기록 저장)
```

**Windows 작업 스케줄러** — 매주 수요일 03:00에 실행:

```powershell
$dir = "C:\경로\github-weekly-ai-agents"
$action = New-ScheduledTaskAction -Execute (Get-Command python).Source -Argument "scripts\weekly_ai_agents.py" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Wednesday -At 3am
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable
Register-ScheduledTask -TaskName "GitHubWeeklyAIAgents" -Action $action -Trigger $trigger -Settings $settings
```

**Linux 서버 cron** — `crontab -e`에 추가:

```bash
CRON_TZ=Asia/Seoul
0 3 * * 3 cd /path/to/github-weekly-ai-agents && /usr/bin/python3 scripts/weekly_ai_agents.py >> weekly.log 2>&1
```

## 문제 해결

| 증상 | 확인할 것 |
| --- | --- |
| `Gmail 로그인에 실패했습니다` | 발신 계정의 2단계 인증이 켜져 있는지, `GMAIL_APP_PASSWORD`가 일반 비밀번호가 아닌 앱 비밀번호인지 |
| `메일 발송에 필요한 설정이 없습니다` | Secret 이름 오타 (`MAIL_FROM`, `MAIL_TO`, `GMAIL_APP_PASSWORD`) |
| 실행은 성공(✓)했는데 메일이 없고 "스타 기록만 저장했습니다" 경고 | 정상입니다. 비교할 기록이 아직 없어(첫 실행이거나 기록이 12시간 미만) 기준만 저장했습니다. 경고에 적힌 시각 이후 실행부터 메일이 발송됩니다 |
| `Resource not accessible by integration` (403) 경고 한 줄 | 정상입니다. Actions 기본 토큰은 다른 저장소의 스타 목록을 읽을 수 없어서, 한 번 확인한 뒤 나머지 조회를 건너뜁니다. 지난 기록이 있는 저장소는 그대로 집계됩니다 |
| `선정된 AI 에이전트가 N개입니다` 오류 | 지난 기록이 있는데도 10개를 채우지 못한 경우입니다. `EXCLUDE_KEYWORDS`·`MAX_PER_OWNER`·`MIN_STARS` 같은 필터를 완화하세요 |
| 메일 머리말에 "지난 실행 기록이 없는 저장소 N곳은 … 빠졌습니다" | 이번 주에 처음 후보가 된 저장소입니다. 다음 실행부터 지난 기록과 비교해 포함됩니다 |
| `Requires authentication` 경고 | `GITHUB_TOKEN`이 없거나 잘못된 경우입니다(로컬 실행 시 `.env` 확인) |
| 수요일 3시가 지났는데 실행 기록이 없음 | 워크플로 파일이 기본 브랜치에 있는지, 워크플로가 비활성화되지 않았는지, 스케줄 지연(수십 분) 여부 |
| `Commit report and star snapshot` 단계 경고 | 기본 브랜치 보호 규칙이 봇의 푸시를 막고 있는지 확인. 메일 발송에는 영향 없음 |

## 바꾸고 싶을 때

- **발송 시각:** 워크플로의 `cron` 값과 `scripts/weekly_ai_agents.py`의 `SCHEDULE_LABEL`(메일 하단 안내 문구)을 함께 수정합니다. 예: 매주 수요일 오전 9시 → `'0 9 * * 3'`, `"매주 수요일 오전 9시(KST)"`
- **받는 사람:** `MAIL_TO` Secret을 수정합니다. 여러 명이면 쉼표로 구분합니다.
- **AI 에이전트 범위:** `scripts/weekly_ai_agents.py`의 `CANDIDATE_QUERIES`(검색어)와 `AGENT_TOPICS`(판별 토픽)를 고치거나, `EXCLUDE_KEYWORDS`로 원치 않는 주제를 뺍니다.
- **개수·기간·소개문 길이:** 같은 파일 맨 위의 `TOP_N`, `WINDOW_DAYS`, `MIN_WORDS`, `MAX_WORDS`를 바꿉니다. 현재 값(10개, 7일, 30~50단어)은 요구사항에 맞춘 것이며, 바꾸면 `tests/`의 테스트도 함께 수정해야 합니다.
