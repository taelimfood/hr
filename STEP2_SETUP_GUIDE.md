# 태림인사총무HR · 2단계 GitHub Actions 자동화 에이전트 & CI 설정 가이드

## 포함된 파일 구조
```text
.github/
  workflows/
    daily_brief.yml    # 매일 07:30 KST 아침 브리핑 캐시 + HR 이메일 알림 (평일 12:30/17:30 날씨·환율 갱신)
    ci_check.yml       # HTML/JS 문법 오류 · 닫히지 않은 태그 · 비밀키 유출 자동 검사
scripts/
  daily_brief_agent.py # 파평면 날씨 · 7개국 환율 · 52시간/촉탁직/긴급위생복 스캔 에이전트
  ci_check.js          # Node.js 20 내장 문법·보안 검증기
data/
  daily_cache.json     # 정적 캐시 파일 (직원 포털 · 관리자 콘솔 · TV 현황판 0.1초 즉시 로딩)
```

## 1. GitHub 저장소에 파일 올리기 (2분)
1. 이 ZIP 파일의 압축을 풀면 `.github`, `scripts`, `data` 폴더가 나옵니다.
2. GitHub 저장소 루트에 그대로 업로드(커밋)합니다.
   - 참고: GitHub 웹에서 업로드할 때는 `.github` 폴더가 숨김 폴더로 보일 수 있으므로, 탐색기에서 **"숨긴 항목 표시"**를 켜거나, GitHub 웹에서 `Add file → Create new file`로 `.github/workflows/daily_brief.yml` 경로를 직접 입력해 붙여넣어도 됩니다.

## 2. GitHub Actions 자동 커밋 권한 켜기 (30초 · 필수)
1. GitHub 저장소 상단 **`Settings`** → 왼쪽 **`Actions` → `General`** 클릭
2. 아래로 내려 **`Workflow permissions`** 항목에서
   **`Read and write permissions`** 선택 후 **`Save`** 클릭
   *(이 설정을 켜야 에이전트가 매일 `data/daily_cache.json`을 자동으로 갱신·저장할 수 있습니다.)*

## 3. GitHub Secrets 등록 (아침 이메일 브리핑 & 식단/52h 스캔용 · 2분)
GitHub 저장소 **`Settings` → `Secrets and variables` → `Actions` → `New repository secret`**에서 아래 값을 등록합니다.

| Secret 이름 | 입력할 값 | 필수 여부 |
|---|---|---|
| `APPS_SCRIPT_URL` | 현재 사용 중인 구글 Apps Script 웹 앱 URL (`https://script.google.com/macros/s/.../exec`) | 권장 (식단·52h·촉탁직·결재 스캔) |
| `HR_ALERT_EMAIL` | 아침 브리핑을 받을 인사총무팀 이메일 (여러 명이면 쉼표 `,`로 구분) | 이메일 알림 시 필수 |
| `SMTP_USER` | 발송용 Gmail 주소 (예: `taelim.hr@gmail.com`) | 이메일 알림 시 필수 |
| `SMTP_APP_PASSWORD` | Gmail 16자리 앱 비밀번호 (Google 계정 → 보안 → 2단계 인증 → 앱 비밀번호 생성) | 이메일 알림 시 필수 |
| `PORTAL_URL` | 직원 포털 주소 (예: `https://아이디.github.io/저장소/index.html`) | 선택 (이메일 하단 바로가기 버튼) |

> **참고:** Secrets를 아직 등록하지 않아도 **파평면 날씨·7개국 환율 정적 캐시**와 **HTML/JS 문법 검증 CI**는 즉시 정상 동작합니다.

## 4. 1클릭 수동 테스트 방법
1. GitHub 저장소 상단 **`Actions`** 탭 클릭
2. 왼쪽 **`태림HR 아침 브리핑 · 캐시 자동화 에이전트`** 선택 → 오른쪽 **`Run workflow`** → 초록색 **`Run workflow`** 클릭
3. 약 10~20초 후 초록색 체크(✅)가 뜨면 `data/daily_cache.json`에 최신 파평면 날씨·환율이 기록되고, Secrets를 넣으셨다면 인사총무팀 메일함으로 아침 브리핑 메일이 도착합니다!
