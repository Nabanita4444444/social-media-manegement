"""HTTP REST API and static frontend server for the scheduler & analytics system."""

from __future__ import annotations

import csv
import io
import json
import mimetypes
import uuid
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from src.adapters import PLATFORM_SPECS, MockSocialAdapter, SocialPlatformAdapter
from src.db import DEFAULT_DB_PATH, db_session, init_db, utc_now_iso
from src.scheduler import SchedulerEngine
from src.smart_engine import optimize_content, recommend_best_times

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class AppContext:
    """Shared runtime dependencies injected into HTTP request handlers."""

    def __init__(
        self,
        db_path: Path | str = DEFAULT_DB_PATH,
        adapter: SocialPlatformAdapter | None = None,
        scheduler: SchedulerEngine | None = None,
        static_dir: Path = STATIC_DIR,
    ) -> None:
        self.db_path = Path(db_path)
        self.adapter = adapter or MockSocialAdapter()
        self.scheduler = scheduler or SchedulerEngine(self.db_path, self.adapter)
        self.static_dir = static_dir


def _latest_snapshots_cte() -> str:
    return """
        WITH latest_snaps AS (
            SELECT * FROM (
                SELECT *,
                       ROW_NUMBER() OVER (
                           PARTITION BY post_target_id ORDER BY captured_at DESC
                       ) AS rn
                FROM analytics_snapshots
            )
            WHERE rn = 1
        )
    """


def _fetch_posts_with_targets(conn: Any, status_filter: str | None = None) -> list[dict[str, Any]]:
    query = "SELECT * FROM posts"
    params: list[Any] = []
    if status_filter:
        query += " WHERE status = ?"
        params.append(status_filter)
    query += " ORDER BY COALESCE(scheduled_at, created_at) DESC"

    posts = [dict(r) for r in conn.execute(query, params).fetchall()]
    if not posts:
        return []

    post_ids = [p["id"] for p in posts]
    placeholders = ",".join("?" for _ in post_ids)
    target_rows = conn.execute(
        f"""
        SELECT pt.*, sa.handle, sa.display_name
        FROM post_targets pt
        JOIN social_accounts sa ON sa.id = pt.social_account_id
        WHERE pt.post_id IN ({placeholders})
        ORDER BY pt.platform ASC
        """,
        post_ids,
    ).fetchall()

    targets_by_post: dict[str, list[dict[str, Any]]] = {pid: [] for pid in post_ids}
    for row in target_rows:
        targets_by_post[row["post_id"]].append(dict(row))

    for post in posts:
        post["hashtags"] = json.loads(post.get("hashtags") or "[]")
        post["targets"] = targets_by_post.get(post["id"], [])
    return posts


def _compute_analytics(conn: Any, platform: str | None = None) -> dict[str, Any]:
    filter_clause = ""
    params: list[Any] = []
    if platform and platform in PLATFORM_SPECS:
        filter_clause = "WHERE ls.platform = ?"
        params.append(platform)

    base_sql = (
        _latest_snapshots_cte()
        + f"""
        SELECT
            ls.platform,
            ls.impressions,
            ls.reach,
            ls.likes,
            ls.comments,
            ls.shares,
            ls.clicks,
            pt.published_at,
            p.id AS post_id,
            p.title,
            p.base_content,
            sa.handle
        FROM latest_snaps ls
        JOIN post_targets pt ON pt.id = ls.post_target_id
        JOIN posts p ON p.id = pt.post_id
        JOIN social_accounts sa ON sa.id = ls.social_account_id
        {filter_clause}
        ORDER BY pt.published_at ASC
        """
    )
    rows = [dict(r) for r in conn.execute(base_sql, params).fetchall()]

    totals = {
        "impressions": 0,
        "reach": 0,
        "likes": 0,
        "comments": 0,
        "shares": 0,
        "clicks": 0,
        "posts_measured": len(rows),
        "engagement_rate": 0.0,
    }
    by_platform_map: dict[str, dict[str, Any]] = {}
    timeline_map: dict[str, dict[str, Any]] = {}
    top_posts: list[dict[str, Any]] = []

    for r in rows:
        imp = int(r["impressions"])
        likes = int(r["likes"])
        comments = int(r["comments"])
        shares = int(r["shares"])
        clicks = int(r["clicks"])
        reach = int(r["reach"])
        interactions = likes + comments + shares

        totals["impressions"] += imp
        totals["reach"] += reach
        totals["likes"] += likes
        totals["comments"] += comments
        totals["shares"] += shares
        totals["clicks"] += clicks

        plat = r["platform"]
        if plat not in by_platform_map:
            by_platform_map[plat] = {
                "platform": plat,
                "label": PLATFORM_SPECS.get(plat, {}).get("label", plat),
                "impressions": 0,
                "interactions": 0,
                "clicks": 0,
                "count": 0,
            }
        p_entry = by_platform_map[plat]
        p_entry["impressions"] += imp
        p_entry["interactions"] += interactions
        p_entry["clicks"] += clicks
        p_entry["count"] += 1

        day_key = (r["published_at"] or utc_now_iso())[:10]
        if day_key not in timeline_map:
            timeline_map[day_key] = {
                "date": day_key,
                "impressions": 0,
                "interactions": 0,
                "clicks": 0,
            }
        timeline_map[day_key]["impressions"] += imp
        timeline_map[day_key]["interactions"] += interactions
        timeline_map[day_key]["clicks"] += clicks

        eng_rate = round((interactions / max(imp, 1)) * 100.0, 2)
        top_posts.append(
            {
                "post_id": r["post_id"],
                "title": r["title"] or r["base_content"][:48],
                "platform": plat,
                "handle": r["handle"],
                "published_at": r["published_at"],
                "impressions": imp,
                "likes": likes,
                "comments": comments,
                "shares": shares,
                "clicks": clicks,
                "engagement_rate": eng_rate,
            }
        )

    total_interactions = totals["likes"] + totals["comments"] + totals["shares"]
    totals["engagement_rate"] = round(
        (total_interactions / max(totals["impressions"], 1)) * 100.0, 2
    )

    for p_entry in by_platform_map.values():
        p_entry["engagement_rate"] = round(
            (p_entry["interactions"] / max(p_entry["impressions"], 1)) * 100.0, 2
        )

    top_posts.sort(key=lambda item: (item["engagement_rate"], item["impressions"]), reverse=True)

    return {
        "totals": totals,
        "by_platform": list(by_platform_map.values()),
        "timeline": sorted(timeline_map.values(), key=lambda d: d["date"]),
        "top_posts": top_posts[:10],
    }


def make_handler(ctx: AppContext) -> type[BaseHTTPRequestHandler]:
    """Bind an AppContext instance to a ThreadingHTTPServer handler class."""

    class SchedulerRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep server stdout concise; errors still surface via JSON responses.
            return

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_csv(self, csv_text: str, filename: str) -> None:
            body = csv_text.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any] | None:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json({"error": "Invalid Content-Length header."}, HTTPStatus.BAD_REQUEST)
                return None
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json({"error": "Malformed JSON request body."}, HTTPStatus.BAD_REQUEST)
                return None
            if not isinstance(parsed, dict):
                self._send_json({"error": "JSON body must be an object."}, HTTPStatus.BAD_REQUEST)
                return None
            return parsed

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)

            if path.startswith("/api/"):
                self._handle_api_get(path, query)
            else:
                self._serve_static(path)

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            self._handle_api_post(path)

        def do_PATCH(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            self._handle_api_patch(path)

        def do_DELETE(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            self._handle_api_delete(path)

        def _serve_static(self, req_path: str) -> None:
            rel = "index.html" if req_path in ("/", "") else req_path.lstrip("/")
            target = (ctx.static_dir / rel).resolve()
            static_root = ctx.static_dir.resolve()
            if not str(target).startswith(str(static_root)) or not target.is_file():
                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
                return

            mime_type, _ = mimetypes.guess_type(str(target))
            content = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime_type or "application/octet-stream")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def _handle_api_get(self, path: str, query: dict[str, list[str]]) -> None:
            if path == "/api/health":
                self._send_json({"status": "ok", "utc_now": utc_now_iso()})
                return

            if path == "/api/overview":
                with db_session(ctx.db_path) as conn:
                    workspace = dict(
                        conn.execute("SELECT * FROM workspaces LIMIT 1").fetchone()
                    )
                    accounts = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT * FROM social_accounts ORDER BY created_at ASC"
                        ).fetchall()
                    ]
                    counts = {
                        row["status"]: row["cnt"]
                        for row in conn.execute(
                            "SELECT status, COUNT(*) AS cnt FROM posts GROUP BY status"
                        ).fetchall()
                    }
                    upcoming = _fetch_posts_with_targets(conn, status_filter="Scheduled")[:5]
                    analytics = _compute_analytics(conn)
                self._send_json(
                    {
                        "workspace": workspace,
                        "platform_specs": PLATFORM_SPECS,
                        "accounts": accounts,
                        "status_counts": counts,
                        "upcoming_posts": upcoming,
                        "analytics_totals": analytics["totals"],
                    }
                )
                return

            if path == "/api/accounts":
                with db_session(ctx.db_path) as conn:
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT * FROM social_accounts ORDER BY created_at ASC"
                        ).fetchall()
                    ]
                self._send_json({"accounts": rows, "platform_specs": PLATFORM_SPECS})
                return

            if path == "/api/posts":
                status_filter = query.get("status", [None])[0]
                with db_session(ctx.db_path) as conn:
                    posts = _fetch_posts_with_targets(conn, status_filter=status_filter)
                self._send_json({"posts": posts})
                return

            if path == "/api/analytics":
                platform = query.get("platform", [None])[0]
                with db_session(ctx.db_path) as conn:
                    analytics = _compute_analytics(conn, platform=platform)
                self._send_json(analytics)
                return

            if path == "/api/analytics/export":
                platform = query.get("platform", [None])[0]
                with db_session(ctx.db_path) as conn:
                    analytics = _compute_analytics(conn, platform=platform)
                buf = io.StringIO()
                writer = csv.writer(buf)
                writer.writerow(
                    [
                        "Post ID",
                        "Title",
                        "Platform",
                        "Account",
                        "Published At",
                        "Impressions",
                        "Likes",
                        "Comments",
                        "Shares",
                        "Clicks",
                        "Engagement Rate (%)",
                    ]
                )
                for row in analytics["top_posts"]:
                    writer.writerow(
                        [
                            row["post_id"],
                            row["title"],
                            row["platform"],
                            row["handle"],
                            row["published_at"],
                            row["impressions"],
                            row["likes"],
                            row["comments"],
                            row["shares"],
                            row["clicks"],
                            row["engagement_rate"],
                        ]
                    )
                self._send_csv(buf.getvalue(), "social-analytics-report.csv")
                return

            if path == "/api/smart/best-times":
                platform = query.get("platform", [None])[0]
                tz_name = query.get("timezone", ["UTC"])[0]
                with db_session(ctx.db_path) as conn:
                    slots = recommend_best_times(conn, platform=platform, tz_name=tz_name)
                self._send_json({"recommendations": slots, "timezone": tz_name})
                return

            self._send_json({"error": "Endpoint not found."}, HTTPStatus.NOT_FOUND)

        def _handle_api_post(self, path: str) -> None:
            if path == "/api/scheduler/run-due":
                results = ctx.scheduler.process_due_posts()
                self._send_json({"processed": results, "count": len(results)})
                return

            if path == "/api/analytics/sync":
                updated = ctx.scheduler.sync_analytics()
                self._send_json({"synced_targets": updated})
                return

            parts = [p for p in path.split("/") if p]

            if len(parts) == 4 and parts[:2] == ["api", "accounts"] and parts[3] == "refresh":
                acc_id = parts[2]
                new_exp = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
                with db_session(ctx.db_path) as conn:
                    cur = conn.execute(
                        """
                        UPDATE social_accounts
                        SET access_token = ?, token_expires_at = ?, status = 'connected'
                        WHERE id = ?
                        """,
                        (f"mock_tok_{uuid.uuid4().hex[:12]}", new_exp, acc_id),
                    )
                    if cur.rowcount == 0:
                        self._send_json({"error": "Account not found."}, HTTPStatus.NOT_FOUND)
                        return
                    account = dict(
                        conn.execute("SELECT * FROM social_accounts WHERE id = ?", (acc_id,)).fetchone()
                    )
                self._send_json({"account": account})
                return

            if len(parts) == 4 and parts[:2] == ["api", "posts"] and parts[3] == "publish-now":
                post_id = parts[2]
                result = ctx.scheduler.publish_post_now(post_id)
                if result.get("status") == "NotFound":
                    self._send_json({"error": "Post not found."}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(result)
                return

            body = self._read_json_body()
            if body is None:
                return

            if path == "/api/accounts":
                platform = (body.get("platform") or "").strip().lower()
                handle = (body.get("handle") or "").strip()
                display_name = (body.get("display_name") or handle).strip()
                followers = int(body.get("followers_count") or 1000)

                if platform not in PLATFORM_SPECS:
                    self._send_json(
                        {"error": f"Unsupported platform '{platform}'."},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                if not handle:
                    self._send_json({"error": "Account handle is required."}, HTTPStatus.BAD_REQUEST)
                    return
                if not handle.startswith("@"):
                    handle = f"@{handle}"

                now_iso = utc_now_iso()
                token_exp = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
                acc_id = f"acc-{uuid.uuid4().hex[:8]}"
                with db_session(ctx.db_path) as conn:
                    ws = conn.execute("SELECT id FROM workspaces LIMIT 1").fetchone()
                    conn.execute(
                        """
                        INSERT INTO social_accounts (
                            id, workspace_id, platform, handle, display_name,
                            followers_count, access_token, token_expires_at, status, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'connected', ?)
                        """,
                        (
                            acc_id,
                            ws["id"],
                            platform,
                            handle,
                            display_name,
                            max(0, followers),
                            f"mock_tok_{uuid.uuid4().hex[:12]}",
                            token_exp,
                            now_iso,
                        ),
                    )
                    created = dict(
                        conn.execute("SELECT * FROM social_accounts WHERE id = ?", (acc_id,)).fetchone()
                    )
                self._send_json({"account": created}, HTTPStatus.CREATED)
                return

            if path == "/api/posts":
                self._create_post(body)
                return

            if path == "/api/smart/optimize":
                content = str(body.get("content") or "")
                platform = str(body.get("platform") or "linkedin").lower()
                tone = str(body.get("tone") or "engaging").lower()
                result = optimize_content(content, platform=platform, tone=tone)
                self._send_json(result)
                return

            self._send_json({"error": "Endpoint not found."}, HTTPStatus.NOT_FOUND)

        def _create_post(self, body: dict[str, Any]) -> None:
            title = str(body.get("title") or "").strip()
            content = str(body.get("base_content") or "").strip()
            raw_tags = body.get("hashtags") or []
            if isinstance(raw_tags, str):
                hashtags = [t.strip() for t in raw_tags.replace(",", " ").split() if t.strip()]
            else:
                hashtags = [str(t).strip() for t in raw_tags if str(t).strip()]

            account_ids = [str(a) for a in (body.get("account_ids") or []) if str(a)]
            scheduled_at = body.get("scheduled_at")
            tz_name = str(body.get("timezone") or "UTC")
            requested_status = str(body.get("status") or ("Scheduled" if scheduled_at else "Draft"))
            media_url = str(body.get("media_url") or "").strip()

            if not account_ids:
                self._send_json(
                    {"error": "Select at least one connected social account."},
                    HTTPStatus.BAD_REQUEST,
                )
                return

            if requested_status == "Scheduled" and not scheduled_at:
                self._send_json(
                    {"error": "scheduled_at is required for Scheduled posts."},
                    HTTPStatus.BAD_REQUEST,
                )
                return

            with db_session(ctx.db_path) as conn:
                placeholders = ",".join("?" for _ in account_ids)
                accounts = conn.execute(
                    f"SELECT * FROM social_accounts WHERE id IN ({placeholders})",
                    account_ids,
                ).fetchall()
                if len(accounts) != len(account_ids):
                    self._send_json(
                        {"error": "One or more selected social accounts were not found."},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return

                validation_errors: list[str] = []
                for acc in accounts:
                    validation_errors.extend(
                        ctx.adapter.validate_content(acc["platform"], content, hashtags)
                    )
                if validation_errors:
                    self._send_json(
                        {"error": "Validation failed", "details": validation_errors},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return

                ws = conn.execute("SELECT id FROM workspaces LIMIT 1").fetchone()
                post_id = f"post-{uuid.uuid4().hex[:8]}"
                now_iso = utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO posts (
                        id, workspace_id, title, base_content, hashtags, media_url, media_type,
                        scheduled_at, timezone, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        post_id,
                        ws["id"],
                        title or content[:40],
                        content,
                        json.dumps(hashtags),
                        media_url,
                        "image" if media_url else "none",
                        scheduled_at,
                        tz_name,
                        requested_status,
                        now_iso,
                        now_iso,
                    ),
                )
                for acc in accounts:
                    conn.execute(
                        """
                        INSERT INTO post_targets (
                            id, post_id, social_account_id, platform, publish_status
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            f"tgt-{uuid.uuid4().hex[:8]}",
                            post_id,
                            acc["id"],
                            acc["platform"],
                            "Pending" if requested_status == "Scheduled" else "Draft",
                        ),
                    )
                created = _fetch_posts_with_targets(conn)
                created_post = next(p for p in created if p["id"] == post_id)
            self._send_json({"post": created_post}, HTTPStatus.CREATED)

        def _handle_api_patch(self, path: str) -> None:
            parts = [p for p in path.split("/") if p]
            if len(parts) != 3 or parts[:2] != ["api", "posts"]:
                self._send_json({"error": "Endpoint not found."}, HTTPStatus.NOT_FOUND)
                return

            post_id = parts[2]
            body = self._read_json_body()
            if body is None:
                return

            with db_session(ctx.db_path) as conn:
                existing = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
                if not existing:
                    self._send_json({"error": "Post not found."}, HTTPStatus.NOT_FOUND)
                    return

                new_title = str(body.get("title", existing["title"]))
                new_content = str(body.get("base_content", existing["base_content"]))
                new_sched = body.get("scheduled_at", existing["scheduled_at"])
                new_status = str(body.get("status", existing["status"]))
                if "scheduled_at" in body and body["scheduled_at"] and existing["status"] == "Draft":
                    new_status = "Scheduled"

                conn.execute(
                    """
                    UPDATE posts
                    SET title = ?, base_content = ?, scheduled_at = ?, status = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_title, new_content, new_sched, new_status, utc_now_iso(), post_id),
                )
                updated = next(p for p in _fetch_posts_with_targets(conn) if p["id"] == post_id)
            self._send_json({"post": updated})

        def _handle_api_delete(self, path: str) -> None:
            parts = [p for p in path.split("/") if p]
            if len(parts) == 3 and parts[:2] == ["api", "posts"]:
                post_id = parts[2]
                with db_session(ctx.db_path) as conn:
                    cur = conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
                    if cur.rowcount == 0:
                        self._send_json({"error": "Post not found."}, HTTPStatus.NOT_FOUND)
                        return
                self._send_json({"deleted": post_id})
                return

            if len(parts) == 3 and parts[:2] == ["api", "accounts"]:
                acc_id = parts[2]
                with db_session(ctx.db_path) as conn:
                    cur = conn.execute("DELETE FROM social_accounts WHERE id = ?", (acc_id,))
                    if cur.rowcount == 0:
                        self._send_json({"error": "Account not found."}, HTTPStatus.NOT_FOUND)
                        return
                self._send_json({"deleted": acc_id})
                return

            self._send_json({"error": "Endpoint not found."}, HTTPStatus.NOT_FOUND)

    return SchedulerRequestHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: Path | str = DEFAULT_DB_PATH,
    seed_demo: bool = True,
) -> tuple[ThreadingHTTPServer, AppContext]:
    """Initialize DB, scheduler engine, and ThreadingHTTPServer."""
    init_db(db_path, seed_demo=seed_demo)
    ctx = AppContext(db_path=db_path)
    server = ThreadingHTTPServer((host, port), make_handler(ctx))
    return server, ctx
