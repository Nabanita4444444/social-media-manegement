"""Smart best-time-to-post recommender and content optimization engine."""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.adapters import PLATFORM_SPECS

WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

BENCHMARK_SLOTS: dict[str, list[tuple[int, int, float]]] = {
    "linkedin": [(1, 9, 86.0), (2, 11, 84.0), (3, 10, 82.0), (1, 14, 78.0), (4, 9, 76.0)],
    "x": [(0, 12, 84.0), (2, 9, 82.0), (3, 17, 80.0), (4, 13, 77.0), (1, 15, 75.0)],
    "instagram": [(2, 11, 88.0), (4, 14, 85.0), (5, 10, 83.0), (1, 18, 81.0), (3, 19, 79.0)],
    "youtube": [(4, 16, 85.0), (5, 11, 83.0), (6, 10, 81.0), (2, 15, 78.0), (3, 17, 76.0)],
}

KEYWORD_HASHTAGS: dict[str, list[str]] = {
    "analytics": ["#Analytics", "#DataDriven", "#MarketingMetrics"],
    "schedule": ["#SocialMediaScheduler", "#ContentCalendar", "#Workflow"],
    "automation": ["#Automation", "#Productivity", "#MarTech"],
    "ai": ["#AIMarketing", "#ContentAI", "#FutureOfWork"],
    "launch": ["#ProductLaunch", "#Innovation", "#StartupGrowth"],
    "design": ["#DesignStudio", "#CreativeWorkflow", "#BrandDesign"],
    "video": ["#VideoMarketing", "#Reels", "#CreatorEconomy"],
    "growth": ["#AudienceGrowth", "#OrganicReach", "#DigitalStrategy"],
    "team": ["#TeamCollaboration", "#AgencyLife", "#ContentOps"],
}


def resolve_timezone(tz_name: str) -> ZoneInfo | timezone:
    """Resolve an IANA timezone name safely, falling back to UTC."""
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return timezone.utc


def _next_occurrence_utc(weekday: int, hour: int, tz: ZoneInfo | timezone) -> str:
    """Compute the next future occurrence for (weekday, hour) in UTC ISO format."""
    now_local = datetime.now(tz)
    days_ahead = (weekday - now_local.weekday()) % 7
    candidate = now_local.replace(hour=hour, minute=0, second=0, microsecond=0) + timedelta(
        days=days_ahead
    )
    if candidate <= now_local + timedelta(minutes=15):
        candidate += timedelta(days=7)
    return candidate.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def recommend_best_times(
    conn: sqlite3.Connection,
    *,
    platform: str | None = None,
    tz_name: str = "UTC",
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Rank optimal posting slots from historical engagement blended with benchmarks."""
    tz = resolve_timezone(tz_name)

    query = """
        SELECT
            pt.platform,
            pt.published_at,
            a.impressions,
            a.likes,
            a.comments,
            a.shares,
            a.clicks
        FROM analytics_snapshots a
        JOIN post_targets pt ON pt.id = a.post_target_id
        WHERE a.id IN (
            SELECT id FROM (
                SELECT id, ROW_NUMBER() OVER (
                    PARTITION BY post_target_id ORDER BY captured_at DESC
                ) AS rn
                FROM analytics_snapshots
            ) WHERE rn = 1
        )
        AND pt.published_at IS NOT NULL
    """
    params: list[Any] = []
    if platform and platform in PLATFORM_SPECS:
        query += " AND pt.platform = ?"
        params.append(platform)

    rows = conn.execute(query, params).fetchall()

    slot_scores: dict[tuple[int, int], list[float]] = defaultdict(list)
    for row in rows:
        try:
            pub_dt = datetime.fromisoformat(row["published_at"])
        except ValueError:
            continue
        if pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
        local_dt = pub_dt.astimezone(tz)
        impressions = max(int(row["impressions"]), 1)
        weighted_eng = (
            int(row["likes"])
            + 2.0 * int(row["comments"])
            + 3.0 * int(row["shares"])
            + 1.5 * int(row["clicks"])
        )
        engagement_pct = (weighted_eng / impressions) * 100.0
        normalized_score = min(99.0, round(50.0 + engagement_pct * 3.2, 1))
        slot_scores[(local_dt.weekday(), local_dt.hour)].append(normalized_score)

    recommendations: list[dict[str, Any]] = []
    seen_slots: set[tuple[int, int]] = set()

    ranked_historical = sorted(
        (
            (slot, round(sum(scores) / len(scores), 1), len(scores))
            for slot, scores in slot_scores.items()
        ),
        key=lambda item: (item[1], item[2]),
        reverse=True,
    )

    for (weekday, hour), score, sample_count in ranked_historical:
        if len(recommendations) >= limit:
            break
        seen_slots.add((weekday, hour))
        recommendations.append(
            {
                "weekday": weekday,
                "weekday_name": WEEKDAY_NAMES[weekday],
                "hour": hour,
                "time_label": f"{WEEKDAY_NAMES[weekday]} {hour:02d}:00",
                "score": score,
                "sample_count": sample_count,
                "source": "historical",
                "next_utc": _next_occurrence_utc(weekday, hour, tz),
                "timezone": str(tz),
            }
        )

    bench_key = platform if platform in BENCHMARK_SLOTS else "linkedin"
    for weekday, hour, bench_score in BENCHMARK_SLOTS[bench_key]:
        if len(recommendations) >= limit:
            break
        if (weekday, hour) in seen_slots:
            continue
        seen_slots.add((weekday, hour))
        recommendations.append(
            {
                "weekday": weekday,
                "weekday_name": WEEKDAY_NAMES[weekday],
                "hour": hour,
                "time_label": f"{WEEKDAY_NAMES[weekday]} {hour:02d}:00",
                "score": bench_score,
                "sample_count": 0,
                "source": "benchmark",
                "next_utc": _next_occurrence_utc(weekday, hour, tz),
                "timezone": str(tz),
            }
        )

    return recommendations


def optimize_content(
    content: str,
    *,
    platform: str = "linkedin",
    tone: str = "engaging",
) -> dict[str, Any]:
    """Score post readability, suggest hashtags, and provide tailored variations."""
    text = (content or "").strip()
    spec = PLATFORM_SPECS.get(platform, PLATFORM_SPECS["linkedin"])
    max_chars = spec["max_chars"]

    score = 55
    tips: list[str] = []

    if len(text) >= 40:
        score += 10
    else:
        tips.append("Add a bit more context (40+ characters) so readers immediately see the value.")

    if len(text) > max_chars:
        score -= 25
        tips.append(f"Trim by {len(text) - max_chars} characters to fit {spec['label']}'s limit.")

    if "?" in text or any(
        cta in text.lower()
        for cta in ("comment", "share", "reply", "learn", "try", "click", "check out", "save")
    ):
        score += 15
    else:
        tips.append("Include a clear call-to-action or question to boost comments and saves.")

    if re.search(r"\d+", text):
        score += 10
    else:
        tips.append("Specific numbers or metrics (e.g., '3 steps', '42% faster') increase clicks.")

    if "\n" in text:
        score += 5
    elif len(text) > 120:
        tips.append("Break long paragraphs into short scannable lines.")

    lowered = text.lower()
    suggested_tags: list[str] = []
    for keyword, tags in KEYWORD_HASHTAGS.items():
        if keyword in lowered:
            for tag in tags:
                if tag not in suggested_tags:
                    suggested_tags.append(tag)
    if not suggested_tags:
        suggested_tags = ["#SocialMedia", "#ContentMarketing", "#Growth"]
    suggested_tags = suggested_tags[: min(5, spec["max_hashtags"])]

    base_clean = text if text else "Share a quick insight with your audience today."
    if tone == "professional":
        variations = [
            f"Key takeaway for teams:\n\n{base_clean}\n\nWhat has worked best in your workflow?",
            f"Quick breakdown -> {base_clean}\n\nSave this post for your next planning sprint.",
        ]
    elif tone == "concise":
        short_version = base_clean[:200].rstrip(" .")
        variations = [
            f"{short_version}. Thoughts?",
            f"Worth noting: {short_version}.",
        ]
    else:
        variations = [
            f"Most teams overlook this:\n\n{base_clean}\n\nWhich step would you try first?",
            f"Quick win for your week -> {base_clean}\n\nDrop a comment if you want the template!",
        ]

    # Respect X character limits on generated variations
    if platform == "x":
        variations = [v[:240].rstrip() for v in variations]

    return {
        "score": max(10, min(100, score)),
        "platform": platform,
        "char_count": len(text),
        "max_chars": max_chars,
        "tips": tips,
        "suggested_hashtags": suggested_tags,
        "variations": variations,
    }
