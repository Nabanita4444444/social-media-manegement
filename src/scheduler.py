"""Background scheduling engine, atomic publishing, retries, and analytics sync."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.adapters import MockSocialAdapter, SocialPlatformAdapter, compose_full_text
from src.db import DEFAULT_DB_PATH, db_session, utc_now_iso

MAX_PUBLISH_RETRIES = 3


class SchedulerEngine:
    """Executes due scheduled posts and refreshes engagement analytics."""

    def __init__(
        self,
        db_path: Path | str = DEFAULT_DB_PATH,
        adapter: SocialPlatformAdapter | None = None,
        poll_interval_seconds: float = 5.0,
    ) -> None:
        self.db_path = Path(db_path)
        self.adapter = adapter or MockSocialAdapter()
        self.poll_interval_seconds = poll_interval_seconds
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._tick_count = 0

    def start(self) -> None:
        """Start the background scheduler daemon thread."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="scheduler-worker", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """Signal the background worker to stop and wait briefly."""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.process_due_posts()
                self._tick_count += 1
                if self._tick_count % 12 == 0:
                    self.sync_analytics()
            except Exception:
                # Keep daemon resilient; individual post errors are stored in DB.
                pass
            self._stop_event.wait(self.poll_interval_seconds)

    def process_due_posts(self, now_iso: str | None = None) -> list[dict[str, Any]]:
        """Find all Scheduled posts with scheduled_at <= now and publish them."""
        cutoff = now_iso or utc_now_iso()
        with self._lock:
            with db_session(self.db_path) as conn:
                due_rows = conn.execute(
                    """
                    SELECT id FROM posts
                    WHERE status = 'Scheduled'
                      AND scheduled_at IS NOT NULL
                      AND scheduled_at <= ?
                    ORDER BY scheduled_at ASC
                    """,
                    (cutoff,),
                ).fetchall()
                due_ids = [row["id"] for row in due_rows]

            results: list[dict[str, Any]] = []
            for post_id in due_ids:
                results.append(self.publish_post_now(post_id))
            return results

    def publish_post_now(self, post_id: str) -> dict[str, Any]:
        """Publish a single post across all its pending/failed targets."""
        with db_session(self.db_path) as conn:
            post = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
            if not post:
                return {"post_id": post_id, "status": "NotFound"}
            if post["status"] == "Published":
                return {"post_id": post_id, "status": "Published"}

            conn.execute(
                "UPDATE posts SET status = 'Publishing', updated_at = ? WHERE id = ?",
                (utc_now_iso(), post_id),
            )

            targets = conn.execute(
                """
                SELECT pt.*, sa.access_token, sa.followers_count, sa.status AS account_status
                FROM post_targets pt
                JOIN social_accounts sa ON sa.id = pt.social_account_id
                WHERE pt.post_id = ?
                """,
                (post_id,),
            ).fetchall()

            hashtags = json.loads(post["hashtags"] or "[]")
            any_retryable_failure = False
            all_published = len(targets) > 0
            errors: list[str] = []
            now_iso = utc_now_iso()

            for tgt in targets:
                if tgt["publish_status"] == "Published":
                    continue

                if tgt["account_status"] != "connected":
                    all_published = False
                    err = "Connected social account is inactive."
                    errors.append(err)
                    conn.execute(
                        """
                        UPDATE post_targets
                        SET publish_status = 'Failed', error_message = ?
                        WHERE id = ?
                        """,
                        (err, tgt["id"]),
                    )
                    continue

                body = tgt["custom_content"] or post["base_content"]
                full_text = compose_full_text(body, hashtags)
                result = self.adapter.publish_post(
                    platform=tgt["platform"],
                    access_token=tgt["access_token"],
                    content=full_text,
                    media_url=post["media_url"],
                )

                if result.success and result.platform_post_id:
                    conn.execute(
                        """
                        UPDATE post_targets
                        SET publish_status = 'Published',
                            platform_post_id = ?,
                            error_message = '',
                            published_at = ?
                        WHERE id = ?
                        """,
                        (result.platform_post_id, now_iso, tgt["id"]),
                    )
                    metrics = self.adapter.fetch_metrics(
                        platform=tgt["platform"],
                        platform_post_id=result.platform_post_id,
                        followers_count=int(tgt["followers_count"]),
                        age_hours=0.5,
                    )
                    conn.execute(
                        """
                        INSERT INTO analytics_snapshots (
                            id, post_target_id, social_account_id, platform,
                            impressions, reach, likes, comments, shares, clicks, captured_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"snap-{uuid.uuid4().hex[:10]}",
                            tgt["id"],
                            tgt["social_account_id"],
                            tgt["platform"],
                            metrics.impressions,
                            metrics.reach,
                            metrics.likes,
                            metrics.comments,
                            metrics.shares,
                            metrics.clicks,
                            now_iso,
                        ),
                    )
                else:
                    all_published = False
                    if result.retryable:
                        any_retryable_failure = True
                    errors.append(result.error_message)
                    conn.execute(
                        """
                        UPDATE post_targets
                        SET publish_status = 'Failed', error_message = ?
                        WHERE id = ?
                        """,
                        (result.error_message, tgt["id"]),
                    )

            retry_count = int(post["retry_count"])
            if all_published:
                final_status = "Published"
                conn.execute(
                    """
                    UPDATE posts
                    SET status = 'Published', published_at = ?, last_error = '', updated_at = ?
                    WHERE id = ?
                    """,
                    (now_iso, now_iso, post_id),
                )
            elif any_retryable_failure and retry_count < MAX_PUBLISH_RETRIES:
                next_retry = retry_count + 1
                backoff_minutes = 2**next_retry
                next_sched = (
                    datetime.now(timezone.utc) + timedelta(minutes=backoff_minutes)
                ).replace(microsecond=0).isoformat()
                final_status = "Scheduled"
                conn.execute(
                    """
                    UPDATE posts
                    SET status = 'Scheduled',
                        retry_count = ?,
                        scheduled_at = ?,
                        last_error = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (next_retry, next_sched, "; ".join(errors), now_iso, post_id),
                )
            else:
                final_status = "Failed"
                conn.execute(
                    """
                    UPDATE posts
                    SET status = 'Failed', last_error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    ("; ".join(errors) or "No target accounts attached.", now_iso, post_id),
                )

            return {"post_id": post_id, "status": final_status, "errors": errors}

    def sync_analytics(self) -> int:
        """Capture fresh analytics snapshots for published post targets."""
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.replace(microsecond=0).isoformat()
        updated = 0
        with db_session(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT pt.id, pt.social_account_id, pt.platform, pt.platform_post_id,
                       pt.published_at, sa.followers_count
                FROM post_targets pt
                JOIN social_accounts sa ON sa.id = pt.social_account_id
                WHERE pt.publish_status = 'Published' AND pt.platform_post_id IS NOT NULL
                """
            ).fetchall()

            for row in rows:
                age_hours = 1.0
                if row["published_at"]:
                    try:
                        pub_dt = datetime.fromisoformat(row["published_at"])
                        if pub_dt.tzinfo is None:
                            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                        age_hours = max(0.25, (now_dt - pub_dt).total_seconds() / 3600.0)
                    except ValueError:
                        pass

                metrics = self.adapter.fetch_metrics(
                    platform=row["platform"],
                    platform_post_id=row["platform_post_id"],
                    followers_count=int(row["followers_count"]),
                    age_hours=age_hours,
                )
                conn.execute(
                    """
                    INSERT INTO analytics_snapshots (
                        id, post_target_id, social_account_id, platform,
                        impressions, reach, likes, comments, shares, clicks, captured_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"snap-{uuid.uuid4().hex[:10]}",
                        row["id"],
                        row["social_account_id"],
                        row["platform"],
                        metrics.impressions,
                        metrics.reach,
                        metrics.likes,
                        metrics.comments,
                        metrics.shares,
                        metrics.clicks,
                        now_iso,
                    ),
                )
                updated += 1
        return updated
