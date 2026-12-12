"""SQLite database initialization, schema management, and demo seeding."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "scheduler.db"


def utc_now_iso() -> str:
    """Return the current UTC timestamp as an ISO-8601 string."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Create a configured SQLite connection with foreign keys enabled."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session(db_path: Path | str = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """Context manager that commits on success and rolls back on error."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    timezone TEXT NOT NULL DEFAULT 'UTC',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS social_accounts (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    handle TEXT NOT NULL,
    display_name TEXT NOT NULL,
    followers_count INTEGER NOT NULL DEFAULT 0,
    access_token TEXT NOT NULL,
    token_expires_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'connected',
    created_at TEXT NOT NULL,
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS posts (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    base_content TEXT NOT NULL,
    hashtags TEXT NOT NULL DEFAULT '[]',
    media_url TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL DEFAULT 'none',
    scheduled_at TEXT,
    timezone TEXT NOT NULL DEFAULT 'UTC',
    status TEXT NOT NULL DEFAULT 'Draft',
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    published_at TEXT,
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS post_targets (
    id TEXT PRIMARY KEY,
    post_id TEXT NOT NULL,
    social_account_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    custom_content TEXT,
    platform_post_id TEXT,
    publish_status TEXT NOT NULL DEFAULT 'Pending',
    error_message TEXT NOT NULL DEFAULT '',
    published_at TEXT,
    FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
    FOREIGN KEY (social_account_id) REFERENCES social_accounts(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS analytics_snapshots (
    id TEXT PRIMARY KEY,
    post_target_id TEXT NOT NULL,
    social_account_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    impressions INTEGER NOT NULL DEFAULT 0,
    reach INTEGER NOT NULL DEFAULT 0,
    likes INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0,
    shares INTEGER NOT NULL DEFAULT 0,
    clicks INTEGER NOT NULL DEFAULT 0,
    captured_at TEXT NOT NULL,
    FOREIGN KEY (post_target_id) REFERENCES post_targets(id) ON DELETE CASCADE,
    FOREIGN KEY (social_account_id) REFERENCES social_accounts(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_posts_status_scheduled
    ON posts(status, scheduled_at);

CREATE INDEX IF NOT EXISTS idx_analytics_target_captured
    ON analytics_snapshots(post_target_id, captured_at);
"""


def init_db(db_path: Path | str = DEFAULT_DB_PATH, seed_demo: bool = True) -> None:
    """Create tables if missing and optionally seed starter demo data."""
    with db_session(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        if seed_demo:
            existing = conn.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0]
            if existing == 0:
                _seed_demo_data(conn)


def _seed_demo_data(conn: sqlite3.Connection) -> None:
    """Populate realistic starter accounts, scheduled posts, and historical analytics."""
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    ws_id = "ws-default"
    conn.execute(
        "INSERT INTO workspaces (id, name, timezone, created_at) VALUES (?, ?, ?, ?)",
        (ws_id, "Growth Studio", "Asia/Kolkata", now.isoformat()),
    )

    accounts = [
        ("acc-linkedin", "linkedin", "@growthstudio", "Growth Studio LinkedIn", 14200),
        ("acc-x", "x", "@growth_hq", "Growth HQ on X", 9850),
        ("acc-instagram", "instagram", "@growthstudio.ig", "Growth Studio IG", 21400),
    ]
    token_exp = (now + timedelta(days=30)).isoformat()
    for acc_id, platform, handle, display_name, followers in accounts:
        conn.execute(
            """
            INSERT INTO social_accounts (
                id, workspace_id, platform, handle, display_name,
                followers_count, access_token, token_expires_at, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'connected', ?)
            """,
            (
                acc_id,
                ws_id,
                platform,
                handle,
                display_name,
                followers,
                f"mock_tok_{uuid.uuid4().hex[:12]}",
                token_exp,
                now.isoformat(),
            ),
        )

    historical_posts = [
        {
            "title": "Q4 Launch Teaser",
            "content": "Big update dropping this week: automate your cross-channel calendar without losing your brand voice.",
            "hashtags": ["#SocialMedia", "#Productivity", "#MarketingTech"],
            "days_ago": 10,
            "hour": 9,
            "accounts": ["acc-linkedin", "acc-x"],
            "metrics": {
                "acc-linkedin": (5400, 4100, 320, 44, 58, 210),
                "acc-x": (3900, 3100, 185, 22, 41, 130),
            },
        },
        {
            "title": "Carousel: 5 Content Hooks",
            "content": "Swipe through 5 opening hooks that boosted our organic reach by 42% this quarter.",
            "hashtags": ["#ContentStrategy", "#CreatorEconomy", "#Growth"],
            "days_ago": 7,
            "hour": 14,
            "accounts": ["acc-instagram", "acc-linkedin"],
            "metrics": {
                "acc-instagram": (9200, 7400, 690, 63, 112, 185),
                "acc-linkedin": (4800, 3600, 275, 31, 49, 165),
            },
        },
        {
            "title": "Behind the Analytics",
            "content": "Why posting at 9 AM isn't universal—let your own audience engagement heatmap guide your schedule.",
            "hashtags": ["#Analytics", "#DataDriven", "#SMM"],
            "days_ago": 4,
            "hour": 11,
            "accounts": ["acc-linkedin", "acc-x", "acc-instagram"],
            "metrics": {
                "acc-linkedin": (6800, 5200, 410, 52, 74, 290),
                "acc-x": (4400, 3500, 230, 29, 55, 175),
                "acc-instagram": (8100, 6500, 580, 48, 86, 140),
            },
        },
        {
            "title": "Weekend Community Poll",
            "content": "Which format drives the most saves for your team: short video clips, carousels, or text threads?",
            "hashtags": ["#Community", "#SocialTips"],
            "days_ago": 2,
            "hour": 18,
            "accounts": ["acc-x", "acc-instagram"],
            "metrics": {
                "acc-x": (3100, 2500, 145, 38, 27, 88),
                "acc-instagram": (7600, 6100, 510, 71, 64, 115),
            },
        },
    ]

    acc_platforms = {a[0]: a[1] for a in accounts}

    for idx, item in enumerate(historical_posts, start=1):
        post_id = f"post-hist-{idx}"
        pub_dt = (now - timedelta(days=item["days_ago"])).replace(hour=item["hour"])
        pub_iso = pub_dt.isoformat()
        conn.execute(
            """
            INSERT INTO posts (
                id, workspace_id, title, base_content, hashtags, media_url, media_type,
                scheduled_at, timezone, status, created_at, updated_at, published_at
            ) VALUES (?, ?, ?, ?, ?, '', 'none', ?, 'UTC', 'Published', ?, ?, ?)
            """,
            (
                post_id,
                ws_id,
                item["title"],
                item["content"],
                json.dumps(item["hashtags"]),
                pub_iso,
                pub_iso,
                pub_iso,
                pub_iso,
            ),
        )
        for acc_id in item["accounts"]:
            target_id = f"tgt-hist-{idx}-{acc_id}"
            platform = acc_platforms[acc_id]
            conn.execute(
                """
                INSERT INTO post_targets (
                    id, post_id, social_account_id, platform, platform_post_id,
                    publish_status, published_at
                ) VALUES (?, ?, ?, ?, ?, 'Published', ?)
                """,
                (
                    target_id,
                    post_id,
                    acc_id,
                    platform,
                    f"{platform}_pub_{idx}_{acc_id[-3:]}",
                    pub_iso,
                ),
            )
            imp, reach, likes, comments, shares, clicks = item["metrics"][acc_id]
            conn.execute(
                """
                INSERT INTO analytics_snapshots (
                    id, post_target_id, social_account_id, platform,
                    impressions, reach, likes, comments, shares, clicks, captured_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"snap-hist-{idx}-{acc_id}",
                    target_id,
                    acc_id,
                    platform,
                    imp,
                    reach,
                    likes,
                    comments,
                    shares,
                    clicks,
                    (pub_dt + timedelta(hours=12)).isoformat(),
                ),
            )

    upcoming = [
        (
            "post-up-1",
            "Weekly Product Roundup",
            "3 workflow automations our creators loved this week—plus a template you can copy today.",
            ["#Automation", "#CreatorWorkflow"],
            (now + timedelta(hours=6)).isoformat(),
            "Scheduled",
            ["acc-linkedin", "acc-x"],
        ),
        (
            "post-up-2",
            "Customer Spotlight Reel",
            "How a 2-person design studio cut social scheduling time by 60% using smart time slots.",
            ["#CaseStudy", "#DesignStudio"],
            (now + timedelta(days=1, hours=10)).isoformat(),
            "Scheduled",
            ["acc-instagram", "acc-linkedin"],
        ),
        (
            "post-up-3",
            "Holiday Campaign Draft",
            "Drafting our end-of-year creator toolkit giveaway—open to feedback from the team!",
            ["#Giveaway", "#CreatorToolkit"],
            None,
            "Draft",
            ["acc-instagram"],
        ),
    ]
    for post_id, title, content, tags, sched_iso, status, acc_ids in upcoming:
        conn.execute(
            """
            INSERT INTO posts (
                id, workspace_id, title, base_content, hashtags, media_url, media_type,
                scheduled_at, timezone, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, '', 'none', ?, 'UTC', ?, ?, ?)
            """,
            (
                post_id,
                ws_id,
                title,
                content,
                json.dumps(tags),
                sched_iso,
                status,
                now.isoformat(),
                now.isoformat(),
            ),
        )
        for acc_id in acc_ids:
            conn.execute(
                """
                INSERT INTO post_targets (
                    id, post_id, social_account_id, platform, publish_status
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    f"tgt-{post_id}-{acc_id}",
                    post_id,
                    acc_id,
                    acc_platforms[acc_id],
                    "Pending" if status == "Scheduled" else "Draft",
                ),
            )
