# history-shorts-tools

역사 쇼츠 채널(**삼남매아빠의 이야기창고**) 운영을 돕는 자동 수집 도구 3종입니다.
GitHub Actions에서 자동으로 돌고, 외부 패키지 없이 파이썬 표준 라이브러리만 씁니다.

| 도구 | 하는 일 | 결과물 | 필요 키 |
| --- | --- | --- | --- |
| ① 유튜브 아웃라이어 수집 | 구독자 대비 조회수가 터진 **소형 역사 채널** 발굴 | `output/youtube_outliers_날짜.csv`·`.md` | `YOUTUBE_API_KEY` |
| ② 보조금24 혜택 수집 | 정부24 공공서비스에 **새로 등록된 혜택** 중 다자녀·취학 자녀 조건 | `output/gov24_latest.json`·`.md` | `GOV24_API_KEY` |
| ③ 최근 30일 훅·포맷 수집 | 최근 30일 **화제가 된 역사 주제와 제목 패턴**을 45초 쇼츠 훅·구성으로 정리 | `data/trending_hooks.md`·`.json` | **없음** |

세 워크플로는 **키가 없으면 실패하지 않고** 안내 문구만 남기고 정상 종료합니다(③은 키가 아예 필요 없습니다).
키를 등록하는 순간부터 자동 수집이 시작됩니다.

> **지금 상태 (2026-12-04)**: 워크플로 파일은 저장소를 만든 Pickle GitHub 앱에 `workflows` 권한이 없어
> 아직 `.github/workflows/` 에 올라가지 않았습니다. 같은 파일을 `workflows-pending/` 에 넣어 두었으니,
> 아래 [워크플로 설치(한 번만)](#워크플로-설치-한-번만) 순서대로 옮기면 자동 실행이 켜집니다.
> 키가 없어도 워크플로는 실패하지 않으므로, 순서는 워크플로 → 키 어느 쪽이 먼저여도 됩니다.

---

## 빠른 시작 (키 2개 등록)

```bash
# 저장소를 클론한 뒤 (gh CLI가 설치·로그인되어 있다면)
gh secret set YOUTUBE_API_KEY   # 붙여넣기 프롬프트에 키 입력
gh secret set GOV24_API_KEY
```

또는 저장소 화면에서 **Settings → Secrets and variables → Actions → New repository secret**.

키를 넣은 뒤 **Actions** 탭 → 워크플로 선택 → **Run workflow** 로 바로 한 번 돌려볼 수 있습니다.

### ① YouTube Data API v3 키 (무료)

1. <https://console.cloud.google.com> 접속 → 상단 프로젝트 선택 → **새 프로젝트**.
2. **API 및 서비스 → 라이브러리** → `YouTube Data API v3` 검색 → **사용 설정**.
3. **API 및 서비스 → 사용자 인증 정보 → 사용자 인증 정보 만들기 → API 키**.
4. 만들어진 키를 복사 → GitHub secret `YOUTUBE_API_KEY` 에 저장.
   - 카드 등록은 필요 없습니다. 무료 쿼터: 하루 10,000 units (검색 100회 버킷 별도).
   - 이 프로젝트는 키를 **읽기 전용 조회**에만 쓰고, 업로드·수정 권한은 쓰지 않습니다.

### ② 보조금24 공공서비스 API 키 (무료)

1. <https://www.data.go.kr/data/15113968/openapi.do> 접속 → **활용신청**.
   (행정안전부_대한민국 공공서비스(혜택) 정보, 무료, 이용허락 제한 없음)
2. 승인되면 **마이페이지 → 데이터활용 → 인증키 발급내역**에서 **일반 인증키** 복사.
   - 'Encoding' 키를 넣어도 되고 'Decoding' 키를 넣어도 됩니다(스크립트가 자동 처리).
3. GitHub secret `GOV24_API_KEY` 에 저장.
   - 개발계정 호출 한도는 보통 하루 1,000회. 이 스크립트는 하루 100~250회 정도만 씁니다.

---

## ① 유튜브 아웃라이어 수집

### 무엇을 하나

1. `config/outliers.json`의 검색어(역사·한국사·삼국시대·전쟁사 등)별로 최근 1년 안에 올라온
   **Shorts(120초 이하)** 를 조회수 순으로 25편씩 가져옵니다.
2. 영상의 채널을 모아 **구독자 수·채널 개설일**을 확인합니다.
3. 채널별 **중위 조회수 ÷ 구독자 수** 배수를 계산해, 아래 기준을 모두 넘는 채널만 남깁니다.

| 기준 | 기본값 | 뜻 |
| --- | --- | --- |
| `max_subscribers` | 50,000 | 구독자가 이보다 적은 채널만 |
| `min_median_views` | 75,000 | 조회수 중위값이 이 이상 |
| `min_multiple` | 10 | 구독자 대비 10배 이상 터진 영상 보유 |
| `max_channel_age_days` | 365 | 개설 1년 이내 채널만 |
| `min_sample_size` | 4 | 표본 영상 4편 이상인 채널만 |

`config/outliers.json`에서 검색어와 기준을 그대로 고칠 수 있습니다.
(검색어를 늘리면 `search.list` 호출이 늘어납니다. 하루 100회 버킷 기준 20개 이하 권장)

### 결과 읽는 법

`output/youtube_outliers_YYYY-MM-DD.md` 의 표에서 배수(`multiple`)가 큰 순서로 봅니다.
"구독자 3천 명인데 중위 조회수 12만" 같은 채널이 나오면, 그 채널의 **제목 패턴·첫 2초 훅·길이**를
벤치마크 후보로 쓰면 됩니다.

### 쿼터

- 검색어 7개 = `search.list` 7회 (하루 100회 버킷 안에서 여유).
- 나머지 호출은 `videos.list`·`channels.list`(각 1 unit)로 하루 10,000 units에 거의 영향 없음.

---

## ② 보조금24 혜택 수집

### 무엇을 하나

1. `serviceList`에서 **등록일시 ≥ 오늘-1일** 인 공공서비스를 최대 3페이지(300건) 가져옵니다.
2. 각 서비스의 `supportConditions`를 조회해 자격 조건 코드를 확인합니다.
3. `--conditions`에 지정한 코드 중 하나라도 해당하면 결과에 남깁니다.

| 조건 코드 | 뜻 |
| --- | --- |
| `JA0411` | 다자녀가구 **(기본값)** |
| `JA0317` | 초등학생 **(기본값)** |
| `JA0318` | 중학생 **(기본값)** |
| `JA0319` | 고등학생 |
| `JA0301` / `JA0303` | 예비부모·난임 / 출산·입양 |
| `JA0412` / `JA0413` | 무주택세대 / 신규전입 |
| `JA0403` | 한부모가정·조손가정 |

코드 전체 목록은 <https://www.data.go.kr/data/15113968/openapi.do> 의 `supportConditions`
출력 항목 표에 있습니다.

### 결과

- `output/gov24_latest.json` — 기계가 읽는 원본(서비스ID·기관·조건·상세URL 등)
- `output/gov24_latest.md` — 사람이 읽는 요약 표

### 실행 옵션

```bash
# 최근 7일, 고등학생 조건까지 추가
python3 scripts/fetch_gov24.py --days 7 --conditions JA0411,JA0317,JA0318,JA0319

# 조건 필터 없이 오늘 등록분 전체
python3 scripts/fetch_gov24.py --days 1 --conditions ""

# 조건 조회를 끄고 목록만 빠르게
python3 scripts/fetch_gov24.py --max-detail-checks 0 --conditions ""
```

---

## ③ 최근 30일 급상승 훅·포맷 수집 (키 불필요)

### 무엇을 하나

최근 30일 동안 세상이 실제로 반응한 역사 주제를 모아, 우리 채널 45초 쇼츠에 바로 쓸
**훅 문장 구조와 포맷**으로 바꿔 `data/trending_hooks.md` 에 정리합니다. 유료 API 키가 필요 없습니다.

| 소스 | 가져오는 것 | 비고 |
| --- | --- | --- |
| 구글 뉴스 RSS (`when:30d`) | 한국사·삼국시대·역사 미스터리·역사 드라마 기사 제목 | 한국어, 사실상 항상 동작 |
| 한국어 위키백과 문서 조회수 | 30일 일별 조회를 합산해 많이 읽힌 역사 인물·사건 + 최근 7일 급증 배수 | Wikimedia REST, 키 없음 |
| Reddit `r/history`·`r/AskHistorians`·`r/korea` | 최근 30일 top 글(추천·댓글) | **데이터센터 IP에서 403으로 막히는 경우가 있음** — 실패해도 계속 진행 |
| Hacker News (Algolia) | 최근 30일 AI·테크 화제글 | 참고용 |

### 결과 읽는 법

`data/trending_hooks.md`

1. **이번 주 포맷 요약** — 이번 후보에서 많이 나온 훅 패턴(질문형·반전·가정·인물·전쟁·목록)과 45초 기본 구성,
   한 주 2편 추천 조합.
2. **상위 추천 3~5건** — 항목마다 원문 링크, 출처·지표(조회수·추천·검색 노출), 한국어 1줄 요약,
   포맷 패턴, **45초 쇼츠 적용안**(0~3초 훅부터 엔드카드까지 초 단위 구성).
3. **더 볼 만한 후보** — 상위에 못 든 후보 링크.
4. **소스 상태** — 이번 실행에서 어느 소스가 성공/실패했는지.

> 주의: 여기 적힌 '적용안'은 **편집 구조 제안**입니다. 사료·사실 확인은 원문으로 하고,
> 채널 원칙(정통 사료 교차 검증·열린 결말·물음표 0개)에 맞춰 다시 쓰세요.

### 실행 옵션

```bash
python3 scripts/fetch_trending_hooks.py                        # 최근 30일, 상위 5건
python3 scripts/fetch_trending_hooks.py --days 7 --top 3       # 최근 7일만
python3 scripts/fetch_trending_hooks.py --no-reddit            # Reddit 시도 생략(빠름)
```

검색어·서브레딧·위키 키워드·소스 가중치는 `config/trending_sources.json` 에서 고칩니다.

---

## 자동 실행 일정

| 워크플로 | 시각(KST) | cron(UTC) |
| --- | --- | --- |
| YouTube 아웃라이어 수집 | 매일 06:30 | `30 21 * * *` |
| 보조금24 혜택 수집 | 매일 07:10 | `10 22 * * *` |
| 최근 30일 훅·포맷 수집 | 매주 월요일 07:30 | `30 22 * * 0` |

결과는 `output/`·`data/` 에 커밋되어 저장소에서 바로 볼 수 있고, Actions 실행마다 아티팩트로도 30일 보관됩니다.
자동 커밋은 `github-actions[bot]` 이름으로 올라가며, `output/`·`data/` 밖의 파일은 건드리지 않습니다.

## 폴더 구조

```
.github/workflows/youtube-outliers.yml    유튜브 수집 워크플로 (설치 후)
.github/workflows/gov24-benefits.yml      보조금24 수집 워크플로 (설치 후)
.github/workflows/weekly_trending_hooks.yml  30일 훅·포맷 워크플로 (설치 후)
workflows-pending/                        위 세 파일의 사본 (설치 전 임시 보관)
config/outliers.json                      검색어·기준 설정
config/trending_sources.json              30일 훅·포맷 수집 설정
scripts/youtube_outliers.py               유튜브 아웃라이어 수집기
scripts/fetch_gov24.py                    보조금24 수집기
scripts/fetch_trending_hooks.py           30일 훅·포맷 수집기
output/                                   실행 결과 (자동 커밋)
data/                                     30일 훅·포맷 결과 (자동 커밋)
```

## 워크플로 설치 (한 번만)

`workflows-pending/` 의 파일을 `.github/workflows/` 로 옮기면 GitHub Actions 가 인식합니다.
웹 화면에서 파일을 **이름만 바꿔** 옮기는 방법입니다(내용 복사·붙여넣기 불필요).

1. <https://github.com/discover2321-design/history-shorts-tools/blob/main/workflows-pending/youtube-outliers.yml> 열기
2. 오른쪽 위 **⋯ → Edit file** (연필 아이콘)
3. 맨 위 파일 이름 칸의 `youtube-outliers.yml` 을 `.github/workflows/youtube-outliers.yml` 로 고치고 **Commit changes**
4. `gov24-benefits.yml` → `.github/workflows/gov24-benefits.yml`, `weekly_trending_hooks.yml` → `.github/workflows/weekly_trending_hooks.yml` 도 같은 방법으로 옮기기
5. `workflows-pending/` 폴더는 지워도 됩니다

옮긴 뒤 **Actions** 탭에 워크플로가 보이면 성공입니다. 이어서 **Settings → Secrets and variables → Actions**
에서 `YOUTUBE_API_KEY`, `GOV24_API_KEY` 를 등록하면 매일 자동 수집이 시작됩니다(30일 훅·포맷은 키 없이 바로 동작).

## 문제 해결

| 증상 | 원인 / 해결 |
| --- | --- |
| 로그에 `[안내] ... 키가 설정되지 않아` | Secret 이름 확인 (`YOUTUBE_API_KEY`, `GOV24_API_KEY`), 등록 후 재실행 |
| `HTTP 403 quotaExceeded` | 그날 YouTube 쿼터 소진. 다음 날 자동 복구(워크플로는 정상 종료) |
| `응답이 JSON이 아닙니다` | 보조금24 활용신청 미승인 또는 잘못된 키. 포털에서 승인 상태 확인 |
| 결과가 0건 | 기준이 빡빡함 → `config/outliers.json` 의 `min_multiple`·`min_median_views` 낮추기 |
| 결과 커밋이 안 됨 | 저장소 Settings → Actions → Workflow permissions 가 **Read and write** 인지 확인 |
| `소스 상태` 에 Reddit 403 | GitHub Actions IP가 Reddit에 막힌 것. 나머지 소스로 문서는 정상 생성됨(무시 가능) |
| 훅·포맷 결과가 너무 적음 | `config/trending_sources.json` 의 `wikipedia.min_total_views` 낮추기, `news_queries` 추가 |

## 라이선스

MIT (아래 LICENSE). 외부 오픈소스 코드를 포함하지 않고, 공개 API 문서만 참고해 작성했습니다.
YouTube·공공데이터포털 각 서비스의 이용약관을 따릅니다.
