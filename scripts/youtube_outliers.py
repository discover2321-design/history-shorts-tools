#!/usr/bin/env python3
"""유튜브 '아웃라이어' 채널 찾기 — 구독자 대비 조회수가 터진 소형 채널 수집.

YouTube Data API v3 키 하나만 있으면 되고, 외부 패키지 없이 파이썬 표준
라이브러리만 사용합니다(설치 단계 없음).

동작
  1. 검색어(config/outliers.json의 queries)별로 최근 N일 안에 올라온
     Shorts(120초 이하)를 조회수 순으로 가져옵니다.
  2. 영상의 채널을 모아 구독자 수·채널 개설일을 확인합니다.
  3. 채널별 '조회수 중위값 ÷ 구독자 수' 배수를 계산해 기준을 넘는 채널만 남깁니다.

결과: output/youtube_outliers_YYYY-MM-DD.{csv,md} + output/outliers_latest.{csv,md}
쿼터: 검색어 1개 = search.list 1회(하루 100회 버킷). 기본 12개 검색어 = 12회.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

API_ROOT = "https://www.googleapis.com/youtube/v3"
KST = timezone(timedelta(hours=9))

GUIDE = """\
[안내] YouTube API 키가 설정되지 않아 수집을 건너뜁니다. (정상 종료)

  1) https://console.cloud.google.com 에서 새 프로젝트를 만들고
     'YouTube Data API v3'를 사용 설정합니다.
  2) 사용자 인증 정보 → API 키 만들기 → 키를 복사합니다. (무료)
  3) GitHub 저장소 → Settings → Secrets and variables → Actions →
     New repository secret 에서 이름 YOUTUBE_API_KEY, 값에 붙여 넣습니다.
  4) Actions 탭에서 'YouTube 아웃라이어 수집' → Run workflow 로 실행합니다.

로컬에서 시험할 때는  YOUTUBE_API_KEY=키 python3 scripts/youtube_outliers.py
"""

DURATION_RE = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")


def iso8601_seconds(value: str) -> int:
    """'PT1M2S' 형식의 길이를 초로 바꿉니다."""
    m = DURATION_RE.fullmatch(value or "")
    if not m:
        return 0
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def api_get(path: str, params: dict, key: str) -> dict:
    """YouTube Data API GET. 일시적 오류는 3회까지 재시도합니다."""
    params = dict(params)
    params["key"] = key
    url = f"{API_ROOT}/{path}?" + urllib.parse.urlencode(params)
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            body = err.read().decode("utf-8", "replace")
            reason = ""
            try:
                reason = json.loads(body)["error"]["errors"][0].get("reason", "")
            except Exception:  # noqa: BLE001 - 오류 본문은 형식이 보장되지 않음
                pass
            if reason in ("quotaExceeded", "dailyLimitExceeded"):
                raise QuotaExceeded(body[:300]) from None
            if err.code in (429, 500, 502, 503) and attempt < 2:
                time.sleep(2 * (attempt + 1))
                last = err
                continue
            raise RuntimeError(f"{path} 호출 실패 HTTP {err.code}: {body[:300]}") from None
        except urllib.error.URLError as err:
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
                last = err
                continue
            raise RuntimeError(f"{path} 네트워크 오류: {err.reason}") from None
    raise RuntimeError(f"{path} 호출 실패: {last}")


class QuotaExceeded(RuntimeError):
    """하루 쿼터 소진."""


def chunks(seq, size=50):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def search_shorts(query: str, key: str, cfg: dict) -> list[dict]:
    after = datetime.now(timezone.utc) - timedelta(days=int(cfg["published_within_days"]))
    data = api_get(
        "search",
        {
            "part": "snippet",
            "q": query,
            "type": "video",
            "order": "viewCount",
            "maxResults": int(cfg["max_results_per_query"]),
            "videoDuration": "short",
            "regionCode": cfg["region_code"],
            "relevanceLanguage": cfg["relevance_language"],
            "publishedAfter": after.strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        key,
    )
    out = []
    for item in data.get("items", []):
        vid = item.get("id", {}).get("videoId")
        snip = item.get("snippet", {})
        if vid:
            out.append(
                {
                    "video_id": vid,
                    "title": snip.get("title", ""),
                    "channel_id": snip.get("channelId", ""),
                    "channel_title": snip.get("channelTitle", ""),
                    "query": query,
                }
            )
    return out


def video_details(ids: list[str], key: str) -> dict:
    found = {}
    for part in chunks(ids):
        data = api_get("videos", {"part": "contentDetails,statistics", "id": ",".join(part)}, key)
        for item in data.get("items", []):
            found[item["id"]] = item
    return found


def channel_details(ids: list[str], key: str) -> dict:
    found = {}
    for part in chunks(ids):
        data = api_get("channels", {"part": "snippet,statistics", "id": ",".join(part)}, key)
        for item in data.get("items", []):
            found[item["id"]] = item
    return found


def evaluate(videos: dict, channels: dict, thresholds: dict) -> list[dict]:
    """채널별로 아웃라이어 여부를 판단해 행 목록을 만듭니다."""
    by_channel: dict[str, list[dict]] = {}
    for v in videos.values():
        by_channel.setdefault(v["channel_id"], []).append(v)

    now = datetime.now(timezone.utc)
    rows = []
    for cid, vids in by_channel.items():
        ch = channels.get(cid)
        if not ch:
            continue
        st = ch.get("statistics", {})
        if st.get("subscriberCount") in (None, "", "0") or st.get("hiddenSubscriberCount"):
            continue  # 구독자 수를 알 수 없으면 배수를 계산할 수 없음
        subs = int(st["subscriberCount"])
        if subs > thresholds["max_subscribers"]:
            continue

        created = ch.get("snippet", {}).get("publishedAt")
        try:
            age_days = (now - datetime.fromisoformat(created.replace("Z", "+00:00"))).days
        except (AttributeError, ValueError):
            age_days = 10**6
        if age_days > thresholds["max_channel_age_days"]:
            continue

        plays = [v["views"] for v in vids]
        if len(plays) < thresholds["min_sample_size"]:
            continue
        median = statistics.median(plays)
        if median < thresholds["min_median_views"]:
            continue
        multiple = median / subs
        if multiple < thresholds["min_multiple"]:
            continue

        best = max(vids, key=lambda v: v["views"])
        rows.append(
            {
                "channel_id": cid,
                "channel": ch["snippet"]["title"],
                "url": f"https://www.youtube.com/channel/{cid}",
                "subscribers": subs,
                "sample": len(plays),
                "median_views": int(median),
                "max_views": int(best["views"]),
                "multiple": round(multiple, 1),
                "age_days": age_days,
                "queries": ", ".join(sorted({v["query"] for v in vids})),
                "top_video": best["title"],
                "top_video_url": f"https://www.youtube.com/shorts/{best['video_id']}",
            }
        )

    rows.sort(key=lambda r: r["multiple"], reverse=True)
    return rows


def write_outputs(rows: list[dict], outdir: str, cfg: dict, meta: dict) -> tuple[str, str]:
    os.makedirs(outdir, exist_ok=True)
    stamp = meta["run_at"].strftime("%Y-%m-%d")
    fields = [
        "channel", "url", "subscribers", "sample", "median_views", "max_views",
        "multiple", "age_days", "queries", "top_video", "top_video_url", "channel_id",
    ]
    csv_path = os.path.join(outdir, f"youtube_outliers_{stamp}.csv")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    th = cfg["thresholds"]
    lines = [
        f"# 유튜브 아웃라이어 — {stamp}",
        "",
        f"- 실행 시각: {meta['run_at'].strftime('%Y-%m-%d %H:%M')} KST",
        f"- 검색 영상: {meta['videos']}편 / 확인 채널: {meta['channels']}개",
        f"- 기준: 구독자 ≤ {th['max_subscribers']:,}명, 중위 조회수 ≥ {th['min_median_views']:,}회, "
        f"배수 ≥ {th['min_multiple']}x, 채널 나이 ≤ {th['max_channel_age_days']}일, 표본 ≥ {th['min_sample_size']}편",
        f"- 결과: **{len(rows)}개** 채널",
        "",
    ]
    if rows:
        lines += ["| # | 채널 | 구독자 | 중위 조회수 | 배수 | 표본 | 대표 영상 |", "|---|---|---|---|---|---|---|"]
        for i, r in enumerate(rows, 1):
            lines.append(
                f"| {i} | [{r['channel']}]({r['url']}) | {r['subscribers']:,} | {r['median_views']:,} | "
                f"**{r['multiple']}x** | {r['sample']} | [{_md(r['top_video'])}]({r['top_video_url']}) |"
            )
    else:
        lines.append("_이번 실행에서는 기준을 넘는 채널이 없습니다. `config/outliers.json`의 기준이나 검색어를 조정해 보세요._")
    lines += ["", "> 조회수·구독자는 실행 시점의 공개 값입니다.", ""]

    md_path = os.path.join(outdir, f"youtube_outliers_{stamp}.md")
    with open(md_path, "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines))
    # 최신본 고정 이름 (대시보드·링크용)
    with open(os.path.join(outdir, "outliers_latest.csv"), "w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    with open(os.path.join(outdir, "outliers_latest.md"), "w", encoding="utf-8") as fp:
        fp.write("\n".join(lines))
    return csv_path, md_path


def _md(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ")


def main() -> int:
    ap = argparse.ArgumentParser(description="YouTube 아웃라이어 채널 수집")
    ap.add_argument("--config", default="config/outliers.json")
    ap.add_argument("--outdir", default="output")
    ap.add_argument("--key", default=os.environ.get("YOUTUBE_API_KEY", ""))
    ap.add_argument("--dry-run", action="store_true", help="API 호출 없이 설정만 확인")
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as fp:
        cfg = json.load(fp)

    if args.dry_run:
        print("검색어", len(cfg["queries"]), "개:", ", ".join(cfg["queries"]))
        print("기준:", json.dumps(cfg["thresholds"], ensure_ascii=False))
        return 0

    if not args.key.strip():
        print(GUIDE)
        return 0

    run_at = datetime.now(KST)
    print(f"[{run_at:%Y-%m-%d %H:%M}] 아웃라이어 수집 시작 — 검색어 {len(cfg['queries'])}개")

    videos: dict[str, dict] = {}
    try:
        for i, query in enumerate(cfg["queries"], 1):
            hits = search_shorts(query, args.key, cfg)
            print(f"  ({i}/{len(cfg['queries'])}) '{query}' → {len(hits)}편")
            for h in hits:
                videos.setdefault(h["video_id"], h)
            if i < len(cfg["queries"]):
                time.sleep(0.3)  # 예의상 간격
    except QuotaExceeded:
        print("[안내] YouTube API 일일 쿼터를 모두 사용했습니다. 내일 다시 실행됩니다.")
        return 0
    except RuntimeError as err:
        print(f"[오류] {err}", file=sys.stderr)
        return 1

    if not videos:
        print("[안내] 검색 결과가 없습니다. 검색어를 확인해 주세요.")
        return 0

    try:
        details = video_details(list(videos), args.key)
        for vid, item in details.items():
            if vid in videos:
                videos[vid]["views"] = int(item.get("statistics", {}).get("viewCount", 0))
                videos[vid]["seconds"] = iso8601_seconds(
                    item.get("contentDetails", {}).get("duration", "")
                )
        # 120초 초과(일반 영상)는 제외
        shorts = {k: v for k, v in videos.items() if 0 < v.get("seconds", 0) <= int(cfg["max_video_seconds"])}
        cids = sorted({v["channel_id"] for v in shorts.values()})
        channels = channel_details(cids, args.key)
    except QuotaExceeded:
        print("[안내] YouTube API 일일 쿼터를 모두 사용했습니다. 내일 다시 실행됩니다.")
        return 0
    except RuntimeError as err:
        print(f"[오류] {err}", file=sys.stderr)
        return 1

    rows = evaluate(shorts, channels, cfg["thresholds"])
    meta = {"run_at": run_at, "videos": len(shorts), "channels": len(cids)}
    csv_path, md_path = write_outputs(rows, args.outdir, cfg, meta)

    print(f"[완료] 쇼츠 {len(shorts)}편 / 채널 {len(cids)}개 확인 → 아웃라이어 {len(rows)}개")
    for r in rows[:10]:
        print(f"  · {r['multiple']:>5}x  {r['channel']}  (구독 {r['subscribers']:,} / 중위 {r['median_views']:,})")
    print(f"  저장: {csv_path}, {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
