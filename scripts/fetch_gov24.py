#!/usr/bin/env python3
"""보조금24(정부 혜택) 최신 등록분 수집 — 다자녀가구 등 조건 필터.

행정안전부 '대한민국 공공서비스(혜택) 정보' 오픈API(data.go.kr 15113968)를
써서 최근 며칠 안에 새로 등록된 혜택을 모으고, supportConditions로
'다자녀가구' 같은 자격 조건을 확인해 걸러냅니다.

결과: output/gov24_latest.json + output/gov24_latest.md
인증키: 공공데이터포털에서 위 API를 '활용신청'하면 발급되는 서비스키(무료).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://api.odcloud.kr/api/gov24/v3"
KST = timezone(timedelta(hours=9))

GUIDE = """\
[안내] 보조금24 API 키가 설정되지 않아 수집을 건너뜁니다. (정상 종료)

  1) https://www.data.go.kr/data/15113968/openapi.do 에 접속해 '활용신청'을 누릅니다.
     (행정안전부_대한민국 공공서비스(혜택) 정보, 무료)
  2) 승인되면 마이페이지 → 데이터활용 → 인증키 발급내역에서 '일반 인증키'를 복사합니다.
  3) GitHub 저장소 → Settings → Secrets and variables → Actions →
     New repository secret 에서 이름 GOV24_API_KEY, 값에 붙여 넣습니다.
  4) Actions 탭에서 '보조금24 혜택 수집' → Run workflow 로 실행합니다.

로컬 시험: GOV24_API_KEY=키 python3 scripts/fetch_gov24.py --days 3
"""

# 자격 조건 코드 (data.go.kr 15113968 supportConditions 출력 항목 기준)
CONDITION_LABELS = {
    "JA0411": "다자녀가구",
    "JA0412": "무주택세대",
    "JA0413": "신규전입",
    "JA0414": "확대가족",
    "JA0317": "초등학생",
    "JA0318": "중학생",
    "JA0319": "고등학생",
    "JA0301": "예비부모/난임",
    "JA0303": "출산/입양",
    "JA0326": "근로자/직장인",
    "JA0327": "구직자/실업자",
    "JA0401": "다문화가족",
    "JA0403": "한부모가정/조손가정",
}
DEFAULT_TARGETS = "JA0411,JA0317,JA0318"


def norm_key(key: str) -> str:
    """포털의 'Encoding' 키(%포함)를 그대로 넣어도 되도록 한 번 풀어 줍니다."""
    key = key.strip()
    return urllib.parse.unquote(key) if "%" in key else key


def api_get(path: str, params: dict, key: str) -> dict:
    params = dict(params)
    params["serviceKey"] = key
    params["returnType"] = "JSON"
    url = f"{BASE}/{path}?" + urllib.parse.urlencode(params, safe="[]:")
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=40) as resp:
                raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw)
        except urllib.error.HTTPError as err:
            body = err.read().decode("utf-8", "replace")[:300]
            if err.code in (429, 500, 502, 503) and attempt < 2:
                time.sleep(2 * (attempt + 1))
                last = f"HTTP {err.code}: {body}"
                continue
            raise RuntimeError(f"{path} 호출 실패 HTTP {err.code}: {body}") from None
        except urllib.error.URLError as err:
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
                last = str(err.reason)
                continue
            raise RuntimeError(f"{path} 네트워크 오류: {err.reason}") from None
        except json.JSONDecodeError:
            raise RuntimeError(
                f"{path} 응답이 JSON이 아닙니다. 인증키가 올바른지, 활용신청이 승인됐는지 확인하세요."
            ) from None
    raise RuntimeError(f"{path} 호출 실패: {last}")


def fetch_conditions(service_id: str, key: str) -> list[str]:
    """서비스 하나의 자격 조건 코드 중 '해당'으로 표시된 것만 돌려줍니다."""
    data = api_get(
        "supportConditions",
        {"page": 1, "perPage": 30, "cond[서비스ID::EQ]": service_id},
        key,
    )
    codes = []
    for row in data.get("data", []) or []:
        for code, label in CONDITION_LABELS.items():
            value = row.get(code)
            if value is None:
                continue
            text = str(value).strip().upper()
            if text in ("Y", "1", "TRUE", "T") and code not in codes:
                codes.append(code)
    return codes


def collect_pages(since: str, pages: int, per_page: int, key: str) -> tuple[list[dict], int]:
    items: list[dict] = []
    seen: set[str] = set()
    total = 0
    for page in range(1, pages + 1):
        data = api_get(
            "serviceList",
            {"page": page, "perPage": per_page, "cond[등록일시::GTE]": since},
            key,
        )
        total = int(data.get("totalCount") or data.get("matchCount") or 0)
        batch = data.get("data", []) or []
        for row in batch:
            sid = str(row.get("서비스ID", "")).strip()
            if not sid or sid in seen:
                continue
            seen.add(sid)
            items.append(row)
        print(f"  · {since} 이후 목록 {page}페이지: {len(batch)}건 (누적 {len(items)}건 / 전체 {total}건)")
        if len(batch) < per_page or len(items) >= total:
            break
        time.sleep(0.2)
    return items, total


def main() -> int:
    ap = argparse.ArgumentParser(description="보조금24 최신 혜택 수집")
    ap.add_argument("--key", default=os.environ.get("GOV24_API_KEY", ""))
    ap.add_argument("--days", type=int, default=1, help="며칠 전 등록분부터 볼지 (기본 1)")
    ap.add_argument("--pages", type=int, default=3, help="목록 최대 페이지 수 (기본 3, 페이지당 100건)")
    ap.add_argument("--per-page", type=int, default=100)
    ap.add_argument("--conditions", default=DEFAULT_TARGETS,
                    help="자격 조건 코드(쉼표). 빈 문자열이면 조건 필터 없이 모두 저장")
    ap.add_argument("--max-detail-checks", type=int, default=120,
                    help="조건 조회(supportConditions) 최대 호출 수")
    ap.add_argument("--outdir", default="output")
    args = ap.parse_args()

    if not args.key.strip():
        print(GUIDE)
        return 0

    key = norm_key(args.key)
    run_at = datetime.now(KST)
    since_dt = run_at - timedelta(days=args.days)
    since = since_dt.strftime("%Y%m%d")
    targets = [c.strip() for c in args.conditions.split(",") if c.strip()]

    print(f"[{run_at:%Y-%m-%d %H:%M}] 보조금24 수집 — 등록일시 ≥ {since}, 조건 {targets or '없음'}")

    try:
        raw_items, total = collect_pages(since, args.pages, args.per_page, key)
    except RuntimeError as err:
        print(f"[오류] {err}", file=sys.stderr)
        print("  · 인증키 오류라면 포털에서 활용신청 승인 여부와 '일반 인증키'인지 확인해 주세요.")
        return 1

    scanned = 0
    matched: list[dict] = []
    for row in raw_items:
        sid = str(row.get("서비스ID", "")).strip()
        codes: list[str] = []
        if targets and scanned < args.max_detail_checks:
            try:
                codes = fetch_conditions(sid, key)
            except RuntimeError as err:
                print(f"  ! 조건 조회 실패({sid}): {err} — 조건 없이 계속합니다.")
            scanned += 1
            time.sleep(0.15)
        hit = [c for c in codes if c in targets] if targets else []
        if targets and not hit:
            continue
        matched.append(
            {
                "서비스ID": sid,
                "서비스명": row.get("서비스명", ""),
                "소관기관명": row.get("소관기관명", ""),
                "서비스분야": row.get("서비스분야", ""),
                "지원대상": row.get("지원대상", ""),
                "신청기한": row.get("신청기한", ""),
                "등록일시": row.get("등록일시", ""),
                "상세URL": row.get("상세조회URL", ""),
                "conditions": codes,
                "condition_names": [CONDITION_LABELS.get(c, c) for c in codes],
                "matched": [CONDITION_LABELS.get(c, c) for c in hit],
            }
        )

    os.makedirs(args.outdir, exist_ok=True)
    payload = {
        "generated_at": run_at.strftime("%Y-%m-%d %H:%M KST"),
        "since": since,
        "target_conditions": [
            {"code": c, "label": CONDITION_LABELS.get(c, c)} for c in targets
        ],
        "source": "행정안전부_대한민국 공공서비스(혜택) 정보 (data.go.kr 15113968)",
        "total_count": total,
        "collected": len(raw_items),
        "condition_checked": scanned,
        "matched_count": len(matched),
        "services": matched,
    }
    json_path = os.path.join(args.outdir, "gov24_latest.json")
    with open(json_path, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=2)

    lines = [
        f"# 보조금24 신규 혜택 — {run_at:%Y-%m-%d}",
        "",
        f"- 등록일시 기준: {since} 이후",
        f"- 조건: {', '.join(f'{c}({CONDITION_LABELS.get(c, c)})' for c in targets) or '필터 없음'}",
        f"- 수집 {len(raw_items)}건 / 전체 {total}건 / 조건 확인 {scanned}건 → **{len(matched)}건**",
        "",
    ]
    if matched:
        lines += ["| 서비스 | 소관기관 | 조건 | 신청기한 | 링크 |", "|---|---|---|---|---|"]
        for s in matched:
            cond = ", ".join(s["condition_names"]) or "-"
            deadline = (s["신청기한"] or "-").replace("\n", " ")[:40]
            link = f"[보기]({s['상세URL']})" if s["상세URL"] else "-"
            lines.append(f"| {s['서비스명']} | {s['소관기관명']} | {cond} | {deadline} | {link} |")
    else:
        lines.append("_오늘 새로 등록된 혜택 중 조건에 맞는 항목이 없습니다._")
    lines += ["", "> 공공데이터포털 보조금24 API 실시간 데이터입니다. 신청 전 상세 페이지에서 조건을 확인하세요.", ""]
    md_path = os.path.join(args.outdir, "gov24_latest.md")
    with open(md_path, "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines))

    print(f"[완료] 수집 {len(raw_items)}건 → 조건 일치 {len(matched)}건")
    for s in matched[:10]:
        print(f"  · {s['서비스명']} ({s['소관기관명']}) {s['matched']}")
    print(f"  저장: {json_path}, {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
