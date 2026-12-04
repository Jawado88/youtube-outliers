"""Find YouTube outliers published in the last N hours.

For each channel in config.yaml, search every keyword, read the stats of the
videos and of their channels, keep the ones that do far better than their
channel's size, and write the results to data/.

Needs the environment variable YOUTUBE_API_KEY.
"""

import csv
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import requests
import yaml

API = "https://www.googleapis.com/youtube/v3"
ROOT = os.path.dirname(os.path.abspath(__file__))
SHORT_MAX_SECONDS = 180


def api_get(endpoint, params, key):
    params = dict(params, key=key)
    r = requests.get(f"{API}/{endpoint}", params=params, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"{endpoint} failed ({r.status_code}): {r.text[:300]}")
    return r.json()


def parse_duration(iso):
    """ISO 8601 duration (PT1H2M3S) -> seconds."""
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x) if x else 0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def chunks(items, size=50):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def search_ids(keyword, cfg, fmt, since, key):
    params = {
        "part": "id",
        "q": keyword,
        "type": "video",
        "order": "viewCount",
        "publishedAfter": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "maxResults": cfg["results_per_keyword"],
        "relevanceLanguage": "en",
    }
    # "short" in the API = under 4 minutes; we filter exactly later on.
    params["videoDuration"] = "short" if fmt == "short" else "any"
    data = api_get("search", params, key)
    return [it["id"]["videoId"] for it in data.get("items", []) if it["id"].get("videoId")]


def fetch_videos(ids, key):
    out = {}
    for part in chunks(ids):
        data = api_get("videos", {"part": "snippet,statistics,contentDetails",
                                  "id": ",".join(part)}, key)
        for v in data.get("items", []):
            out[v["id"]] = v
    return out


def fetch_channels(ids, key):
    out = {}
    for part in chunks(ids):
        data = api_get("channels", {"part": "statistics", "id": ",".join(part)}, key)
        for c in data.get("items", []):
            out[c["id"]] = c
    return out


def score_videos(videos, channels, rules, fmt, now):
    rows = []
    for vid, v in videos.items():
        sn, st = v["snippet"], v.get("statistics", {})
        secs = parse_duration(v["contentDetails"].get("duration"))
        is_short = secs <= SHORT_MAX_SECONDS
        if (fmt == "short") != is_short:
            continue
        ch = channels.get(sn["channelId"], {}).get("statistics", {})
        if ch.get("hiddenSubscriberCount"):
            continue
        subs = int(ch.get("subscriberCount", 0))
        views = int(st.get("viewCount", 0))
        likes = int(st.get("likeCount", 0))
        published = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
        hours = max((now - published).total_seconds() / 3600, 1)
        vph = views / hours
        ratio = views / subs if subs else 0
        engagement = likes / views if views else 0
        if (subs < rules["min_subscribers"] or views < rules["min_views"]
                or vph < rules["min_views_per_hour"] or ratio < rules["min_ratio"]
                or engagement < rules["min_engagement"]):
            continue
        rows.append({
            "title": sn["title"],
            "channel": sn["channelTitle"],
            "url": f"https://www.youtube.com/watch?v={vid}",
            "published_utc": published.strftime("%Y-%m-%d %H:%M"),
            "hours_since_publish": round(hours, 1),
            "views": views,
            "views_per_hour": round(vph),
            "subscribers": subs,
            "views_to_subs": round(ratio, 2),
            "engagement": round(engagement, 4),
            "duration_s": secs,
            # Rank: how far above channel size, weighted by speed.
            "score": round(ratio * math.log10(vph + 10), 2),
            "keyword": v.get("_keyword", ""),
        })
    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows


def run_channel(name, rules, cfg, key, now):
    fmt = rules.get("format", "long")
    since = now - timedelta(hours=rules.get("lookback_hours", cfg["lookback_hours"]))
    ids, kw_of = [], {}
    for kw in rules["keywords"]:
        try:
            found = search_ids(kw, cfg, fmt, since, key)
        except RuntimeError as e:
            print(f"[{name}] search '{kw}' skipped: {e}", file=sys.stderr)
            continue
        for vid in found:
            if vid not in kw_of:
                kw_of[vid] = kw
                ids.append(vid)
    videos = fetch_videos(ids, key)
    for vid, v in videos.items():
        v["_keyword"] = kw_of.get(vid, "")
    channels = fetch_channels(sorted({v["snippet"]["channelId"] for v in videos.values()}), key)
    rows = score_videos(videos, channels, rules, fmt, now)[: cfg["top_n"]]
    print(f"[{name}] {len(ids)} videos checked, {len(rows)} outliers kept")
    return rows


def write_outputs(name, rows, now):
    folder = os.path.join(ROOT, "data", name)
    os.makedirs(folder, exist_ok=True)
    payload = {"channel": name, "generated_utc": now.strftime("%Y-%m-%d %H:%M"),
               "count": len(rows), "outliers": rows}
    for fname in (f"{now:%Y-%m-%d}.json", "latest.json"):
        with open(os.path.join(folder, fname), "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    with open(os.path.join(folder, "latest.csv"), "w", newline="", encoding="utf-8") as f:
        fields = list(rows[0].keys()) if rows else ["title"]
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def main():
    key = os.environ.get("YOUTUBE_API_KEY")
    if not key:
        sys.exit("YOUTUBE_API_KEY is not set.")
    with open(os.path.join(ROOT, "config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    now = datetime.now(timezone.utc)
    for name, rules in cfg["channels"].items():
        write_outputs(name, run_channel(name, rules, cfg, key, now), now)


if __name__ == "__main__":
    main()
