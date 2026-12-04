#!/usr/bin/env python3
"""최근 30일 급상승 역사·AI 쇼츠 훅·포맷 수집 — API 키 없이 공개 소스만 사용.

'Last 30 Days' 방식으로 최근 30일 동안 반응이 컸던 역사 주제와 제목 패턴을 모아
우리 채널(삼남매아빠의 이야기창고) 45초 쇼츠에 바로 쓸 수 있는 훅/포맷 아이디어로 정리합니다.

소스 (모두 무료·키 불필요)
  1) 구글 뉴스 RSS   — 한국어 역사 기사 검색(when:30d). 실제로 화제가 된 기사 제목.
  2) 한국어 위키백과 문서 조회수 — 최근 30일 일별 조회수를 모아 '최근 7일 급상승' 문서 탐지.
  3) Reddit 공개 JSON — r/history, r/AskHistorians, r/korea 최근 30일 top.
     (GitHub Actions·데이터센터 IP에서는 403으로 막히는 경우가 많아 실패해도 계속 진행)
  4) Hacker News Algolia — 최근 30일 AI·테크 화제글(점수순).

결과: data/trending_hooks.md (사람이 읽는 문서) + data/trending_hooks.json (기계용)
설정: config/trending_sources.json

사용 예
  python3 scripts/fetch_trending_hooks.py                  # 기본 30일
  python3 scripts/fetch_trending_hooks.py --days 7 --top 3  # 최근 7일, 상위 3건
  python3 scripts/fetch_trending_hooks.py --no-reddit       # Reddit 시도 생략(빠름)
"""
from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

KST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (compatible; history-shorts-trending-hooks/1.0; +https://github.com/discover2321-design/history-shorts-tools)"

DEFAULT_CONFIG = {
    "days": 30,
    "top": 5,
    "news_queries": [
        "한국사 when:{days}d",
        "역사 미스터리 when:{days}d",
        "삼국시대 when:{days}d",
        "조선 역사 when:{days}d",
        "역사 드라마 when:{days}d",
        "역사적 사실 when:{days}d",
    ],
    "reddit_subreddits": ["history", "AskHistorians", "korea"],
    "reddit_limit": 40,
    "wikipedia": {
        "project": "ko.wikipedia",
        "min_total_views": 5000,
        "keywords": [
            "역사", "조선", "고려", "신라", "백제", "고구려", "삼국", "가야", "발해",
            "왕조", "왕", "대왕", "전쟁", "대첩", "반란", "침략", "독립", "항일",
            "일제", "임진", "병자", "문무", "세종", "이순신", "정조", "태조", "연개소문",
            "김춘추", "유신", "사건", "사료", "유물", "발굴", "고분", "궁궐", "왕릉",
        ],
        "exclude_keywords": ["위키백과:", "특수:", "포털:", "파일:", "분류:", "틀:"],
    },
    "hackernews": {
        "queries": ["history", "AI"],
        "min_points": 120,
        "top": 2,
    },
    "source_weights": {"wikipedia": 1.0, "gnews": 0.9, "reddit": 0.8, "hn": 0.55},
}


# ---------------------------------------------------------------- 유틸
def log(msg: str) -> None:
    print(msg, flush=True)


def http_get(url: str, timeout: int = 30, retries: int = 2) -> bytes:
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as err:
            # 4xx는 재시도해도 같으므로 바로 올려 보냅니다(호출부가 상태를 기록).
            if err.code < 500 or attempt >= retries:
                raise
            last = err
            time.sleep(2 * (attempt + 1))
        except (urllib.error.URLError, TimeoutError) as err:
            last = err
            if attempt >= retries:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"요청 실패: {last}")


def http_json(url: str, timeout: int = 30, retries: int = 2) -> dict:
    return json.loads(http_get(url, timeout=timeout, retries=retries).decode("utf-8", "replace"))


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text or "")
    return html.unescape(text).strip()


HANGUL = re.compile(r"[가-힣]")


def has_hangul(text: str) -> bool:
    return bool(HANGUL.search(text or ""))


def normalize_title(title: str) -> str:
    t = re.sub(r"\[[^\]]*\]|\([^)]*\)|〈[^〉]*〉|《[^》]*》", " ", title or "")
    t = re.sub(r"[^0-9A-Za-z가-힣]+", "", t)
    return t.lower()[:80]


# ---------------------------------------------------------------- 훅 패턴 분석
PATTERNS = {
    "counterfactual": {
        "label": "가정·반사실 (만약에, 그날)",
        "ko": ["만약", "만약에", "했다면", "아니었다면", "없었다면"],
        "en": ["what if", "if ", "would have", "could have"],
        "recipe": (
            "0~3초 \"만약 {핵심}, 그날의 선택이 달라졌다면\" / "
            "3~12초 실제 사료 팩트 1개({숫자}) / 12~30초 갈림길 제시(사실 vs 가정 경계 표시) / "
            "30~42초 결말을 열어 두고 \"그랬다면 지금 우리는\" / 42~45초 댓글 질문 + 구독"
        ),
    },
    "question": {
        "label": "질문형 훅",
        "ko": ["왜 ", "어떻게", "무엇", "누가", "진짜", "정말", "과연", "있을까", "일까"],
        "en": ["why ", "how ", "what ", "who "],
        "recipe": (
            "0~3초 질문을 그대로 던지기 — \"{핵심}\" / "
            "3~12초 우리가 배운 통설 1문장 / 12~28초 사료·숫자({숫자})로 통설 흔들기 / "
            "'그런데 말입니다' 정적 0.6초 / 28~42초 답을 미룬 열린 결말 / 42~45초 이지선다 댓글 질문"
        ),
    },
    "reversal": {
        "label": "반전·통념 뒤집기",
        "ko": ["알고 보니", "사실은", "반전", "통설", "아니었다", "틀렸다", "몰랐던", "숨겨진", "비밀", "미스터리", "수수께끼"],
        "en": ["myth", "actually", "not ", "secret", "forgotten", "hidden", "misunderstood", "mystery"],
        "recipe": (
            "0~3초 \"{핵심}\" — 모두가 아는 사실을 한 줄로 / "
            "3~10초 그 통설이 퍼진 이유 / 10~26초 사료 원문·유물로 반전({숫자}) / "
            "중앙 스탬프로 결정적 숫자·한자 1회 / 26~42초 반전이 남긴 것 / 42~45초 \"여러분은 어느 쪽을 믿으시나요\""
        ),
    },
    "person": {
        "label": "인물 비극·서사",
        "ko": ["죽", "살해", "처형", "비극", "억울", "유배", "멸문", "마지막", "최후"],
        "en": ["death", "killed", "executed", "assassinated", "last ", "tragic"],
        "recipe": (
            "0~3초 결과부터 — \"{핵심}\" / 3~12초 그는 누구였나(직위·시대) / "
            "12~28초 결정적 장면 + 사료 근거({숫자}) / 28~40초 그 뒤에 남은 사람들 / "
            "40~45초 \"이름 없이 사라진 사람은 또 누구일까\" 열린 질문"
        ),
    },
    "conflict": {
        "label": "전쟁·대결 구도",
        "ko": ["전쟁", "침략", "대첩", "반란", "공격", "포위", "함락", "맞서", "격파"],
        "en": ["war", "battle", "siege", "invasion", "revolt", "defeat"],
        "recipe": (
            "0~3초 병력·날짜 숫자로 시작 — \"{숫자}, {핵심}\" / "
            "3~12초 전황 한 줄 / 12~28초 승패를 가른 변수 1개(지형·보급·배신) / "
            "28~40초 기록이 갈리는 지점 / 40~45초 \"그날 승리는 누구 덕이었을까\""
        ),
    },
    "general": {
        "label": "서사·정보형",
        "ko": [],
        "en": [],
        "recipe": (
            "0~3초 결과·장면 하나로 시작 — \"{핵심}\" / 3~12초 인물·시대·배경 1문장 / "
            "12~28초 사료 근거와 숫자({숫자}) / 28~40초 통설과 다른 지점 1개 / "
            "40~45초 \"여러분은 어떻게 생각하시나요\" 열린 질문 + 구독"
        ),
    },
    "list": {
        "label": "목록·비교형",
        "ko": ["가지", "3가지", "5가지", "top", "순위", "비교"],
        "en": ["top ", "best ", "worst ", "vs", "versus", "reasons"],
        "recipe": (
            "0~3초 \"{핵심}\" 개수 예고 / 예고한 개수만큼 1컷 1항목으로 분리(번호 임팩트 팝업) / "
            "각 항목 사료 근거 1줄 + 숫자({숫자}) / 마지막 항목이 가장 강한 반전 / 40~45초 요약 + 댓글 질문"
        ),
    },
}

# 알파/키워드 → 한국어 라벨 (영문 제목의 '기계 요약'에 사용)
EN_GLOSS = [
    (r"\bplague|epidemic|pandemic\b", "역병"),
    (r"\bsiege|fortress|wall\b", "공성전·성"),
    (r"\bassassinat|murder|killed\b", "암살·죽음"),
    (r"\bforgotten|unknown|hidden|secret\b", "잊힌·숨겨진 기록"),
    (r"\bmyth|misconception|actually\b", "통설 반전"),
    (r"\bking|queen|emperor|pharaoh\b", "왕·군주"),
    (r"\bempire|dynasty|kingdom\b", "왕조·제국"),
    (r"\bwar|battle|army|soldier\b", "전쟁"),
    (r"\barchaeolog|excavat|tomb|grave\b", "고고학·발굴"),
    (r"\bmap|border|territory\b", "지도·영토"),
    (r"\bAI\b|artificial intelligence|LLM|model\b", "AI"),
    (r"\bvideo|shorts|youtube\b", "영상"),
]


def detect_patterns(title: str) -> list[str]:
    low = (title or "").lower()
    found = []
    for key, spec in PATTERNS.items():
        if key == "general":
            continue
        if any(w in low for w in spec["ko"]) or any(w in low for w in spec["en"]):
            found.append(key)
    return found


# 우리 채널과 무관한 기사(퀴즈 정답·시세·정치·연예 등)를 걸러내는 말
NOISE = re.compile(
    r"(퀴즈|정답|당첨|응모|이벤트|채용|공모|부고|인사말|시세|주가|증시|코스피|코스닥|"
    r"환율|비트코인|로또|리그|야구|축구|예매|티켓|날씨|운세|대출|금리|청약|부동산|"
    r"선거|국회|탄핵|검찰|구속|영장|파업|최저임금|물가|반도체|스타트업|상장|주주|"
    r"쿠폰|할인|특가|공동구매|광고|협찬|연예|아이돌|드라마 시청률)",
    re.I,
)

# 역사 소재 판별용 구체 키워드 ('역사'처럼 넓은 말은 약한 가중치만)
SUBJECTS = [
    "삼국", "고구려", "백제", "신라", "가야", "발해", "고려", "조선", "대한제국",
    "일제", "임진", "병자", "정유재란", "전쟁", "대첩", "반란", "왕조", "대왕",
    "장군", "사료", "유물", "유적", "발굴", "고분", "왕릉", "궁궐", "금석문",
    "삼국사기", "삼국유사", "조선왕조실록", "문무", "연개소문", "김춘추", "이순신",
    "세종", "정조", "광개토", "장수왕", "을지문덕", "계백", "흑치상지", "고연무",
    "부흥군", "독립운동", "항일", "고고학", "의자왕", "선덕여왕", "김유신", "태종무열왕",
]
EVIDENCE = re.compile(r"(미스터리|반전|숨겨진|몰랐던|비밀|수수께끼|발굴|유물|사료|진짜|실화|왜 |어떻게)", re.I)


def relevance(title: str) -> float:
    """역사 소재로서 우리 채널과 얼마나 맞는지 0~1."""
    hits = [s for s in SUBJECTS if s in (title or "")]
    score = min(len(hits) * 0.2, 0.6)
    if EVIDENCE.search(title or ""):
        score += 0.2
    if len(set(hits)) >= 2:
        score += 0.2
    if "역사" in (title or ""):
        score += 0.1
    return min(score, 1.0)


def is_noise(title: str) -> bool:
    return bool(NOISE.search(title or ""))


def extract_numbers(title: str) -> str:
    nums = re.findall(r"\d[\d,.]*(?:\s?(?:년|만|명|개|척|일|세기|%|원))?", title or "")
    cleaned = []
    for n in nums:
        n = n.strip().rstrip(",.")
        if not n or len(n.replace(".", "")) < 2 and not n.endswith(("년", "만", "명", "개", "척", "일", "세기", "%", "원")):
            continue
        cleaned.append(n)
    return "·".join(dict.fromkeys(cleaned[:2])) if cleaned else "핵심 숫자 1개(연도·병력·기간)"


def hook_strength(title: str, patterns: list[str]) -> float:
    """제목이 훅으로 얼마나 강한지 0~1."""
    score = 0.0
    if "?" in title or "？" in title:
        score += 0.20
    if re.search(r"\d", title or ""):
        score += 0.15
    if re.search(r"(최초|최악|유일|가장|단 1|only|first|worst|most)", title or "", re.I):
        score += 0.12
    if re.search(r"(몰랐던|숨겨진|진짜|실화|반전|알고 보니|forgotten|secret|myth)", title or "", re.I):
        score += 0.15
    score += min(len(patterns) * 0.12, 0.30)
    length = len(title or "")
    if 15 <= length <= 70:
        score += 0.08
    return max(0.0, min(score, 1.0))


def top_pattern(patterns: list[str]) -> str:
    for key in ("counterfactual", "reversal", "question", "person", "conflict", "list"):
        if key in patterns:
            return key
    return "general"


def core_phrase(title: str, limit: int = 34) -> str:
    t = (title or "").strip()
    for _ in range(3):  # "- 언론사" "| 채널명" 같은 꼬리를 여러 번 벗겨 냅니다
        stripped = re.sub(r"\s*[-–|]\s*[^-–|]{1,40}$", "", t).strip()
        if stripped == t:
            break
        t = stripped
    t = re.sub(r"^\[[^\]]{1,30}\]\s*", "", t)  # [단독]·[칼럼] 같은 머리 제거
    t = re.sub(r"^(인터뷰|칼럼|사설|기고|오피니언|단독)\]\s*", "", t)
    t = re.sub(r'^["“\'〈《\[]+|[>"”\'〉》\]]+$', "", t).strip()
    t = re.sub(r"\s+", " ", t)
    return t if len(t) <= limit else t[: limit - 1] + "…"


def en_gloss(title: str) -> str:
    labels = [ko for pat, ko in EN_GLOSS if re.search(pat, title or "", re.I)]
    return "·".join(dict.fromkeys(labels[:3]))


def hook_idea(item: dict) -> str:
    if item["source"] == "wikipedia":
        core = core_phrase(item["title"], 30) or "이 인물"
        return (
            f"0~3초 \"{{core}}\" 이름만 띄우고 30일 조회수 그래프 보여주기 / "
            "3~12초 이 인물을 우리가 아는 한 문장 / 12~28초 사료 속 결정적 장면 1개(원문 인용) / "
            "28~40초 '왜 이번 달 다시 검색됐나' — 드라마·기사·유적 발굴 연결 / 40~45초 열린 질문 + 구독".replace("{core}", core)
        )
    key = top_pattern(item.get("patterns") or [])
    recipe = PATTERNS[key]["recipe"]
    core = core_phrase(item["title"])
    nums = extract_numbers(core_phrase(item["title"], 90))
    return recipe.replace("{핵심}", core or "이 주제").replace("{숫자}", nums)


def one_line(item: dict) -> str:
    src = item["source"]
    if src == "gnews":
        return core_phrase(item["title"], 90)
    if src == "wikipedia":
        m = item["meta"]
        if m.get("spike", 0) >= 1.2:
            return (
                f"위키백과 '{item['title']}' 문서 조회가 최근 7일 사이 평소의 "
                f"{m['spike']:.1f}배로 급증했습니다 — '{item['title']}' 관련 관심이 지금 올라오는 중."
            )
        return (
            f"위키백과 '{item['title']}' 문서가 이번 달 {m['views_total']:,}회 읽혔습니다 — "
            "(최근 7일 " f"{m['views_7d']:,}회) 꾸준히 찾는 주제입니다."
        )
    if src == "reddit":
        g = en_gloss(item["title"])
        return f"[해외 반응] {g + ' — ' if g else ''}원문: {core_phrase(item['title'], 70)}"
    if src == "hn":
        g = en_gloss(item["title"])
        return f"[AI·테크 화제] {g + ' — ' if g else ''}원문: {core_phrase(item['title'], 70)}"
    return core_phrase(item["title"], 90)


# ---------------------------------------------------------------- 소스: 구글 뉴스 RSS
def fetch_gnews(queries: list[str], days: int, since: datetime) -> tuple[list[dict], str]:
    items: dict[str, dict] = {}
    errors = []
    ok = 0
    for q in queries:
        query = q.format(days=days)
        url = (
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote(query)
            + "&hl=ko&gl=KR&ceid=KR:ko"
        )
        try:
            raw = http_get(url, timeout=30)
            root = ET.fromstring(raw)
        except Exception as err:  # noqa: BLE001
            errors.append(f"{query}: {type(err).__name__}")
            continue
        ok += 1
        for node in root.iter("item"):
            title = strip_html(node.findtext("title") or "")
            link = (node.findtext("link") or "").strip()
            pub = node.findtext("pubDate") or ""
            try:
                when = parsedate_to_datetime(pub).astimezone(KST)
            except Exception:  # noqa: BLE001
                when = None
            if when and when < since:
                continue
            key = normalize_title(title)
            if not title or not key:
                continue
            if is_noise(title) or relevance(title) < 0.2:
                continue
            if key in items:
                items[key]["meta"]["queries"].add(query.split(" when")[0])
                continue
            items[key] = {
                "source": "gnews",
                "bucket": "history",
                "title": title,
                "url": link,
                "published": when.strftime("%Y-%m-%d") if when else "",
                "meta": {"queries": {query.split(" when")[0]}, "publisher": strip_html(node.findtext("source") or "")},
            }
    note = f"{ok}/{len(queries)}개 검색어 성공"
    if errors:
        note += " · 실패 " + ", ".join(errors[:3])
    return list(items.values()), note


# ---------------------------------------------------------------- 소스: 위키백과 조회수
def fetch_wikipedia(cfg: dict, days: int, now: datetime) -> tuple[list[dict], str]:
    project = cfg.get("project", "ko.wikipedia")
    min_views = int(cfg.get("min_total_views", 5000))
    keywords = cfg.get("keywords") or []
    exclude = cfg.get("exclude_keywords") or []

    totals: dict[str, int] = {}
    recent: dict[str, int] = {}
    days_ok = 0
    last_err = ""
    for back in range(days):
        day = (now - timedelta(days=back)).astimezone(timezone.utc)
        url = (
            f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/"
            f"{project}/all-access/{day:%Y/%m/%d}"
        )
        try:
            data = http_json(url, timeout=25, retries=1)
        except Exception as err:  # noqa: BLE001
            last_err = f"{type(err).__name__}"
            continue
        days_ok += 1
        for row in data.get("items", [{}])[0].get("articles", []):
            article = row.get("article") or ""
            views = int(row.get("views") or 0)
            if not article or any(x in article for x in exclude):
                continue
            totals[article] = totals.get(article, 0) + views
            if back < 7:
                recent[article] = recent.get(article, 0) + views

    picked = []
    for article, total in totals.items():
        if total < min_views:
            continue
        if keywords and not any(k in article for k in keywords):
            continue
        if re.fullmatch(r"\d{1,4}년", article or ""):
            continue
        r = recent.get(article, 0)
        baseline_days = max(days - 7, 1)
        baseline = max((total - r) / baseline_days, 1.0)
        spike = (r / 7) / baseline
        if spike < 1.2 and total < min_views * 3:
            continue
        picked.append(
            {
                "source": "wikipedia",
                "bucket": "history",
                "title": article,
                "title_ko": article,
                "url": "https://ko.wikipedia.org/wiki/" + urllib.parse.quote(article.replace(" ", "_")),
                "published": "",
                "signal": min(spike / 4.0, 1.0) * 0.45 + min(total / 80000, 1.0) * 0.55,
                "meta": {"views_total": total, "views_7d": r, "spike": spike},
            }
        )
    picked.sort(key=lambda x: x["signal"], reverse=True)
    note = f"{days_ok}/{days}일 수집 · 후보 {len(picked)}건"
    if days_ok == 0:
        note = f"실패({last_err})"
    return picked[:12], note


# ---------------------------------------------------------------- 소스: Reddit
def fetch_reddit(subs: list[str], limit: int, days: int) -> tuple[list[dict], str]:
    items, failed = [], []
    for sub in subs:
        url = f"https://www.reddit.com/r/{sub}/top.json?t=month&limit={limit}&raw_json=1"
        try:
            data = http_json(url, timeout=25, retries=1)
        except Exception as err:  # noqa: BLE001
            code = getattr(err, "code", "")
            failed.append(f"r/{sub} {type(err).__name__}{f' {code}' if code else ''}")
            continue
        for child in data.get("data", {}).get("children", []):
            d = child.get("data") or {}
            if d.get("over_18") or d.get("stickied"):
                continue
            created = d.get("created_utc") or 0
            if created and (time.time() - created) > days * 86400 + 86400:
                continue
            title = (d.get("title") or "").strip()
            if not title:
                continue
            score = int(d.get("score") or 0)
            comments = int(d.get("num_comments") or 0)
            items.append(
                {
                    "source": "reddit",
                    "bucket": "history",
                    "title": title,
                    "url": "https://www.reddit.com" + (d.get("permalink") or ""),
                    "published": datetime.fromtimestamp(created, KST).strftime("%Y-%m-%d") if created else "",
                    "signal": min(math.log10(max(score, 1)) / 4.0, 1.0) * 0.7
                    + min(math.log10(max(comments, 1)) / 3.5, 1.0) * 0.3,
                    "meta": {"score": score, "comments": comments, "subreddit": d.get("subreddit", sub)},
                }
            )
    note = f"{len(subs) - len(failed)}/{len(subs)}개 서브레딧 성공 · 후보 {len(items)}건"
    if failed:
        note += " · 실패 " + ", ".join(failed[:3])
    return items, note


# ---------------------------------------------------------------- 소스: Hacker News
def fetch_hn(cfg: dict, since_ts: int) -> tuple[list[dict], str]:
    items, errors, ok = [], [], 0
    seen = set()
    for q in cfg.get("queries") or ["history"]:
        url = (
            "https://hn.algolia.com/api/v1/search?query="
            + urllib.parse.quote(q)
            + "&tags=story&hitsPerPage=30&numericFilters="
            + urllib.parse.quote(f"created_at_i>{since_ts},points>{int(cfg.get('min_points', 120))}")
        )
        try:
            data = http_json(url, timeout=25, retries=1)
            ok += 1
        except Exception as err:  # noqa: BLE001
            errors.append(f"{q}: {type(err).__name__}")
            continue
        for hit in data.get("hits", []):
            oid = hit.get("objectID")
            if not oid or oid in seen:
                continue
            seen.add(oid)
            title = strip_html(hit.get("title") or hit.get("story_title") or "")
            if not title:
                continue
            points = int(hit.get("points") or 0)
            comments = int(hit.get("num_comments") or 0)
            items.append(
                {
                    "source": "hn",
                    "bucket": "ai",
                    "title": title,
                    "url": hit.get("url") or f"https://news.ycombinator.com/item?id={oid}",
                    "published": (hit.get("created_at") or "")[:10],
                    "signal": min(math.log10(max(points, 1)) / 4.2, 1.0) * 0.7
                    + min(math.log10(max(comments, 1)) / 3.5, 1.0) * 0.3,
                    "meta": {"points": points, "comments": comments},
                }
            )
    items.sort(key=lambda x: x["signal"], reverse=True)
    note = f"{ok}/{len(cfg.get('queries') or [])}개 검색 성공 · 후보 {len(items)}건"
    if errors:
        note += " · 실패 " + ", ".join(errors[:2])
    return items[: int(cfg.get("top", 2)) * 3], note


# ---------------------------------------------------------------- 점수·문서화
def score_items(items: list[dict], weights: dict, now: datetime, days: int) -> list[dict]:
    for it in items:
        patterns = detect_patterns(it["title"])
        it["patterns"] = patterns
        it["hook"] = hook_strength(it["title"], patterns)
        it["relevance"] = relevance(it["title"]) if it["bucket"] == "history" else 0.0
        base = it.get("signal")
        if base is None:  # gnews: 조회·추천 같은 인기 지표가 없어 훅·검색어 중복으로 대체
            base = min(0.35 + max(len(it["meta"].get("queries") or []) - 1, 0) * 0.10, 0.55)
        recency = 0.0
        if it.get("published"):
            try:
                age = (now - datetime.strptime(it["published"], "%Y-%m-%d").replace(tzinfo=KST)).days
                recency = max(0.0, 1.0 - age / max(days, 1)) * 0.1
            except ValueError:
                recency = 0.0
        it["score"] = round(
            float(weights.get(it["source"], 0.6)) * base
            + 0.30 * it["relevance"]
            + 0.20 * it["hook"]
            + recency
            + (0.05 if has_hangul(it["title"]) else 0.0),
            4,
        )
    return items


def pick_top(items: list[dict], top_n: int) -> list[dict]:
    """한 소스가 상위를 독식하지 않도록 소스별 상한(최대 top_n-2, 최소 2)을 두고,
    같은 인물·사건을 다룬 기사는 하나만 남깁니다."""
    cap = max(2, top_n - 2)

    def entities(it: dict) -> set[str]:
        return {s for s in SUBJECTS if s in (it["title"] or "")}

    picked, used, seen_ent = [], {}, []
    for it in items:
        if used.get(it["source"], 0) >= cap:
            continue
        ent = entities(it)
        dup = False
        for prev in seen_ent:
            if ent and prev and len(ent & prev) / len(ent | prev) >= 0.34:
                dup = True
                break
        if dup:
            continue
        picked.append(it)
        seen_ent.append(ent)
        used[it["source"]] = used.get(it["source"], 0) + 1
        if len(picked) >= top_n:
            return picked
    for it in items:
        if it in picked:
            continue
        picked.append(it)
        if len(picked) >= top_n:
            break
    return picked


def render_md(items: list[dict], ai_items: list[dict], status: dict, now: datetime, days: int, top_n: int) -> str:
    hist_all = [it for it in items if it["bucket"] == "history"]
    hist = pick_top(hist_all, top_n)
    rest = [it for it in hist_all if it not in hist][:5]
    src_label = {"gnews": "구글 뉴스", "wikipedia": "위키백과 조회수", "reddit": "Reddit", "hn": "Hacker News"}

    # 이번 주 포맷 집계
    counter: dict[str, int] = {}
    for it in hist:
        for p in it["patterns"]:
            counter[p] = counter.get(p, 0) + 1
    top_formats = sorted(counter.items(), key=lambda kv: kv[1], reverse=True)

    L: list[str] = []
    L.append(f"# 최근 {days}일 급상승 역사·AI 쇼츠 훅·포맷 — {now:%Y-%m-%d}")
    L.append("")
    L.append(
        f"수집 시각: **{now:%Y-%m-%d %H:%M} KST** · 기간: **{now - timedelta(days=days):%Y-%m-%d} ~ {now:%Y-%m-%d}** · "
        f"소스: 구글 뉴스 RSS · 위키백과 문서 조회수 · Reddit(가능할 때) · Hacker News"
    )
    L.append("")
    L.append("> 45초 쇼츠 기획용 참고 문서입니다. 실제 사료 확인은 반드시 원문으로 하고,")
    L.append("> 아래 '적용안'은 편집 구조 제안이지 사실 검증이 아닙니다.")
    L.append("")

    if top_formats:
        L.append("## 이번 주 포맷 요약")
        L.append("")
        L.append("| 훅 패턴 | 후보 수 | 45초 기본 구성 |")
        L.append("|---|---|---|")
        for key, cnt in top_formats[:4]:
            spec = PATTERNS[key]
            L.append(f"| {spec['label']} | {cnt} | {spec['recipe'].split('/')[0].strip()} → … |")
        L.append("")
        if len(top_formats) >= 2 and top_formats[0][0] != top_formats[1][0]:
            combo = (
                f"**① {PATTERNS[top_formats[0][0]]['label']}** 1편 + "
                f"**② {PATTERNS[top_formats[1][0]]['label']}** 1편"
            )
        else:
            combo = f"**{PATTERNS[top_formats[0][0]]['label']}** 중심 1편 + 다른 패턴 1편"
        L.append(f"추천 조합(한 주 2편 기준): {combo} — 같은 패턴만 연속으로 쓰면 채널 리듬이 단조로워집니다.")
        L.append("")

    L.append(f"## 상위 추천 {len(hist)}건")
    L.append("")
    if not hist:
        L.append("_이번 실행에서는 추천할 후보를 만들지 못했습니다. 아래 '소스 상태'를 확인하세요._")
        L.append("")
    for i, it in enumerate(hist, 1):
        pats = [PATTERNS[p]["label"] for p in it["patterns"][:2]] or [PATTERNS["general"]["label"]]
        metric = ""
        m = it["meta"]
        if it["source"] == "wikipedia":
            metric = f"30일 조회 {m['views_total']:,} · 최근 7일 {m['views_7d']:,}"
            if m.get("spike", 0) >= 1.2:
                metric += f" (직전 대비 {m['spike']:.1f}배)"
        elif it["source"] == "reddit":
            metric = f"추천 {m['score']:,} · 댓글 {m['comments']:,} · r/{m['subreddit']}"
        elif it["source"] == "hn":
            metric = f"포인트 {m['points']:,} · 댓글 {m['comments']:,}"
        else:
            metric = "검색 노출: " + ", ".join(sorted(m.get("queries") or [])) if m.get("queries") else "화제 기사"
        when = f" · {it['published']}" if it.get("published") else ""
        pub = f" · {m['publisher']}" if it["source"] == "gnews" and m.get("publisher") else ""
        L.append(f"### {i}. {core_phrase(it['title'], 80)}")
        L.append("")
        L.append(f"- **원문**: {it['url']}")
        L.append(f"- **출처**: {src_label.get(it['source'], it['source'])}{pub}{when} · 지표: {metric}")
        L.append(f"- **한국어 1줄 요약**: {one_line(it)}")
        L.append(f"- **포맷 패턴**: {' + '.join(pats)}")
        L.append(f"- **45초 쇼츠 적용안**: {hook_idea(it)}")
        L.append("")

    if rest:
        L.append("### 더 볼 만한 후보")
        L.append("")
        for it in rest:
            L.append(f"- {core_phrase(it['title'], 70)} — {it['url']}")
        L.append("")

    if ai_items:
        L.append("## AI·테크 쪽 참고 (채널 축과 무관한 글이 섞일 수 있습니다)")
        L.append("")
        for it in ai_items[:2]:
            L.append(f"- **{core_phrase(it['title'], 80)}** ({it['published'] or '최근'}, 포인트 {it['meta'].get('points', 0):,})")
            L.append(f"  - {it['url']}")
            L.append(f"  - 요약: {one_line(it)}")
            L.append(f"  - 적용안: {hook_idea(it)}")
        L.append("")

    L.append("## 소스 상태")
    L.append("")
    L.append("| 소스 | 상태 |")
    L.append("|---|---|")
    for key, label in (("gnews", "구글 뉴스 RSS"), ("wikipedia", "위키백과 조회수"), ("reddit", "Reddit top(30일)"), ("hn", "Hacker News")):
        L.append(f"| {label} | {status.get(key, '실행 안 함')} |")
    L.append("")
    L.append(
        "> Reddit은 GitHub Actions 같은 데이터센터 IP에서 403으로 막히는 경우가 있습니다. "
        "그때도 나머지 소스로 문서는 정상 생성됩니다."
    )
    L.append("")
    L.append("---")
    L.append("")
    L.append("_이 파일은 `scripts/fetch_trending_hooks.py`가 생성합니다. 직접 수정해도 다음 실행에서 덮어써집니다._")
    L.append("")
    return "\n".join(L)


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description="최근 30일 급상승 역사·AI 쇼츠 훅·포맷 수집")
    ap.add_argument("--config", default="config/trending_sources.json")
    ap.add_argument("--days", type=int)
    ap.add_argument("--top", type=int)
    ap.add_argument("--outdir", default="data")
    ap.add_argument("--no-reddit", action="store_true")
    args = ap.parse_args()

    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(args.config):
        try:
            with open(args.config, encoding="utf-8") as fp:
                user_cfg = json.load(fp)
            for k, v in user_cfg.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
        except Exception as err:  # noqa: BLE001
            log(f"[경고] 설정 파일을 읽지 못해 기본값으로 진행합니다: {err}")

    days = args.days or int(cfg.get("days", 30))
    top_n = args.top or int(cfg.get("top", 5))
    now = datetime.now(KST)
    since = now - timedelta(days=days)

    log(f"[{now:%Y-%m-%d %H:%M}] 최근 {days}일 훅·포맷 수집 시작")

    status: dict[str, str] = {}
    history: list[dict] = []
    ai: list[dict] = []

    # 1) 구글 뉴스
    g, status["gnews"] = fetch_gnews(cfg["news_queries"], days, since)
    log(f"  · 구글 뉴스: {len(g)}건 ({status['gnews']})")
    history += g

    # 2) 위키백과
    w, status["wikipedia"] = fetch_wikipedia(cfg["wikipedia"], days, now)
    log(f"  · 위키백과: {len(w)}건 ({status['wikipedia']})")
    history += w

    # 3) Reddit
    if args.no_reddit:
        status["reddit"] = "생략(--no-reddit)"
    else:
        r, status["reddit"] = fetch_reddit(
            cfg["reddit_subreddits"], int(cfg.get("reddit_limit", 40)), days
        )
        log(f"  · Reddit: {len(r)}건 ({status['reddit']})")
        history += r

    # 4) Hacker News
    h, status["hn"] = fetch_hn(cfg["hackernews"], int(since.timestamp()))
    log(f"  · Hacker News: {len(h)}건 ({status['hn']})")
    ai += h

    scored = score_items(history, cfg["source_weights"], now, days)
    ai_scored = score_items(ai, cfg["source_weights"], now, days)

    # 제목 중복 제거(같은 사건이 여러 소스에)
    seen, dedup = set(), []
    for it in sorted(scored, key=lambda x: x["score"], reverse=True):
        key = normalize_title(it["title"])[:40]
        if key and key in seen:
            continue
        seen.add(key)
        dedup.append(it)
    scored = dedup
    ai_scored.sort(key=lambda x: x["score"], reverse=True)

    os.makedirs(args.outdir, exist_ok=True)
    md = render_md(scored, ai_scored, status, now, days, top_n)
    md_path = os.path.join(args.outdir, "trending_hooks.md")
    with open(md_path, "w", encoding="utf-8") as fp:
        fp.write(md)

    payload = {
        "generated_at": now.strftime("%Y-%m-%d %H:%M KST"),
        "window_days": days,
        "sources": status,
        "recommended": [
            {
                "title": it["title"],
                "url": it["url"],
                "source": it["source"],
                "published": it.get("published", ""),
                "patterns": it["patterns"],
                "one_line": one_line(it),
                "hook_idea": hook_idea(it),
                "score": it["score"],
                "meta": it["meta"] if it["source"] != "gnews" else {"queries": sorted(it["meta"].get("queries") or [])},
            }
            for it in pick_top(scored, top_n)
        ],
        "ai_reference": [
            {"title": it["title"], "url": it["url"], "points": it["meta"].get("points", 0)}
            for it in ai_scored[:2]
        ],
    }
    json_path = os.path.join(args.outdir, "trending_hooks.json")
    with open(json_path, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=2)

    if not scored and not ai_scored:
        log("[경고] 모든 소스에서 후보를 얻지 못했습니다. 소스 상태를 확인하세요.")
        for k, v in status.items():
            log(f"  - {k}: {v}")
        return 0

    log(f"[완료] 후보 {len(scored)}건(역사) · {len(ai_scored)}건(AI) → 상위 {len(payload['recommended'])}건")
    for it in payload["recommended"]:
        log(f"  · [{it['source']}] {it['title'][:60]}")
    log(f"  저장: {md_path}, {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
