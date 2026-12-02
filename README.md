# history-shorts-tools

역사 쇼츠 채널(**삼남매아빠의 이야기창고**) 운영을 돕는 자동 수집 도구 2종입니다.
GitHub Actions에서 매일 자동으로 돌고, 외부 패키지 없이 파이썬 표준 라이브러리만 씁니다.

| 도구 | 하는 일 | 결과물 | 필요 키 |
| --- | --- | --- | --- |
| ① 유튜브 아웃라이어 수집 | 구독자 대비 조회수가 터진 **소형 역사 채널** 발굴 | `output/youtube_outliers_날짜.csv`·`.md` | `YOUTUBE_API_KEY` |
| ② 보조금24 혜택 수집 | 정부24 공공서비스에 **새로 등록된 혜택** 중 다자녀·취학 자녀 조건 | `output/gov24_latest.json`·`.md` | `GOV24_API_KEY` |

두 워크플로는 **키가 없으면 실패하지 않고** 안내 문구만 남기고 정상 종료합니다.
키를 등록하는 순간부터 자동 수집이 시작됩니다.

> **지금 상태 (2026-12-02)**: 워크플로 파일 2개는 저장소를 만든 Pickle GitHub 앱에 `workflows` 권한이 없어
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

## 자동 실행 일정

| 워크플로 | 시각(KST) | cron(UTC) |
| --- | --- | --- |
| YouTube 아웃라이어 수집 | 매일 06:30 | `30 21 * * *` |
| 보조금24 혜택 수집 | 매일 07:10 | `10 22 * * *` |

결과는 `output/` 에 커밋되어 저장소에서 바로 볼 수 있고, Actions 실행마다 아티팩트로도 30일 보관됩니다.
자동 커밋은 `github-actions[bot]` 이름으로 올라가며, `output/` 밖의 파일은 건드리지 않습니다.

## 폴더 구조

```
.github/workflows/youtube-outliers.yml   유튜브 수집 워크플로 (설치 후)
.github/workflows/gov24-benefits.yml     보조금24 수집 워크플로 (설치 후)
workflows-pending/                       위 두 파일의 사본 (설치 전 임시 보관)
config/outliers.json                     검색어·기준 설정
scripts/youtube_outliers.py              유튜브 아웃라이어 수집기
scripts/fetch_gov24.py                   보조금24 수집기
output/                                  실행 결과 (자동 커밋)
```

## 워크플로 설치 (한 번만)

`workflows-pending/` 의 두 파일을 `.github/workflows/` 로 옮기면 GitHub Actions 가 인식합니다.
웹 화면에서 파일을 **이름만 바꿔** 옮기는 방법입니다(내용 복사·붙여넣기 불필요).

1. <https://github.com/discover2321-design/history-shorts-tools/blob/main/workflows-pending/youtube-outliers.yml> 열기
2. 오른쪽 위 **⋯ → Edit file** (연필 아이콘)
3. 맨 위 파일 이름 칸의 `youtube-outliers.yml` 을 `.github/workflows/youtube-outliers.yml` 로 고치고 **Commit changes**
4. `gov24-benefits.yml` 도 같은 방법으로 `.github/workflows/gov24-benefits.yml` 로 옮기기
5. `workflows-pending/` 폴더는 지워도 됩니다

옮긴 뒤 **Actions** 탭에 두 워크플로가 보이면 성공입니다. 이어서 **Settings → Secrets and variables → Actions**
에서 `YOUTUBE_API_KEY`, `GOV24_API_KEY` 를 등록하면 매일 자동 수집이 시작됩니다.

## 문제 해결

| 증상 | 원인 / 해결 |
| --- | --- |
| 로그에 `[안내] ... 키가 설정되지 않아` | Secret 이름 확인 (`YOUTUBE_API_KEY`, `GOV24_API_KEY`), 등록 후 재실행 |
| `HTTP 403 quotaExceeded` | 그날 YouTube 쿼터 소진. 다음 날 자동 복구(워크플로는 정상 종료) |
| `응답이 JSON이 아닙니다` | 보조금24 활용신청 미승인 또는 잘못된 키. 포털에서 승인 상태 확인 |
| 결과가 0건 | 기준이 빡빡함 → `config/outliers.json` 의 `min_multiple`·`min_median_views` 낮추기 |
| 결과 커밋이 안 됨 | 저장소 Settings → Actions → Workflow permissions 가 **Read and write** 인지 확인 |

## 라이선스

MIT (아래 LICENSE). 외부 오픈소스 코드를 포함하지 않고, 공개 API 문서만 참고해 작성했습니다.
YouTube·공공데이터포털 각 서비스의 이용약관을 따릅니다.
