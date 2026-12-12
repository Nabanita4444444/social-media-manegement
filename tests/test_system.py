"""Unit and HTTP handler integration tests for Smart Social Media Scheduler & Analytics."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.adapters import MockSocialAdapter
from src.db import db_session, init_db
from src.scheduler import SchedulerEngine
from src.server import AppContext, make_handler
from src.smart_engine import optimize_content, recommend_best_times


class _InMemorySocket:
    """Minimal socket-like wrapper to exercise BaseHTTPRequestHandler in-process."""

    def __init__(self, raw_request: bytes) -> None:
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, *args, **kwargs):
        if "r" in mode:
            return self._rfile
        return self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def raw_response(self) -> bytes:
        return self._wfile.getvalue()


class TestAdaptersAndSmartEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"
        init_db(self.db_path, seed_demo=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_x_character_limit_validation(self) -> None:
        adapter = MockSocialAdapter()
        long_text = "x" * 281
        errors = adapter.validate_content("x", long_text, [])
        self.assertTrue(any("280" in err for err in errors))

        ok_errors = adapter.validate_content("linkedin", long_text, ["#Marketing"])
        self.assertEqual(ok_errors, [])

    def test_best_times_returns_ranked_slots(self) -> None:
        with db_session(self.db_path) as conn:
            slots = recommend_best_times(conn, platform="linkedin", tz_name="Asia/Kolkata", limit=5)
        self.assertEqual(len(slots), 5)
        self.assertTrue(any(s["source"] == "historical" for s in slots))
        scores = [s["score"] for s in slots]
        self.assertTrue(all(0 < sc <= 100 for sc in scores))

    def test_content_optimizer_scores_and_suggests_tags(self) -> None:
        result = optimize_content(
            "3 analytics tips to grow your schedule workflow! What do you think?",
            platform="linkedin",
            tone="engaging",
        )
        self.assertGreaterEqual(result["score"], 80)
        self.assertTrue(len(result["suggested_hashtags"]) >= 1)
        self.assertEqual(len(result["variations"]), 2)


class TestSchedulerLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "sched.db"
        init_db(self.db_path, seed_demo=True)
        self.engine = SchedulerEngine(self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _insert_post(self, post_id: str, content: str, scheduled_iso: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with db_session(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO posts (
                    id, workspace_id, title, base_content, hashtags,
                    scheduled_at, timezone, status, created_at, updated_at
                ) VALUES (?, 'ws-default', ?, ?, '[]', ?, 'UTC', 'Scheduled', ?, ?)
                """,
                (post_id, post_id, content, scheduled_iso, now_iso, now_iso),
            )
            conn.execute(
                """
                INSERT INTO post_targets (
                    id, post_id, social_account_id, platform, publish_status
                ) VALUES (?, ?, 'acc-linkedin', 'linkedin', 'Pending')
                """,
                (f"tgt-{post_id}", post_id),
            )

    def test_due_post_publishes_and_records_analytics(self) -> None:
        due_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        self._insert_post("post-due-ok", "Scheduled release update", due_iso)

        processed = self.engine.process_due_posts()
        self.assertTrue(any(p["post_id"] == "post-due-ok" and p["status"] == "Published" for p in processed))

        with db_session(self.db_path) as conn:
            snaps = conn.execute(
                "SELECT * FROM analytics_snapshots WHERE post_target_id = 'tgt-post-due-ok'"
            ).fetchall()
            self.assertEqual(len(snaps), 1)
            self.assertGreater(snaps[0]["impressions"], 0)

    def test_transient_error_triggers_retry_backoff(self) -> None:
        due_iso = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        self._insert_post("post-retry", "[FAIL_TRANSIENT] Temporary outage", due_iso)

        res = self.engine.publish_post_now("post-retry")
        self.assertEqual(res["status"], "Scheduled")

        with db_session(self.db_path) as conn:
            row = conn.execute("SELECT retry_count, status FROM posts WHERE id = 'post-retry'").fetchone()
            self.assertEqual(row["retry_count"], 1)
            self.assertEqual(row["status"], "Scheduled")

    def test_permanent_error_marks_failed(self) -> None:
        due_iso = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        self._insert_post("post-perm-fail", "[FAIL_PERMANENT] Rejected content", due_iso)

        res = self.engine.publish_post_now("post-perm-fail")
        self.assertEqual(res["status"], "Failed")


class TestHttpApiIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "api.db"
        init_db(self.db_path, seed_demo=True)
        self.ctx = AppContext(db_path=self.db_path)
        self.handler_cls = make_handler(self.ctx)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _request(self, method: str, path: str, payload: dict | None = None) -> tuple[int, str]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        headers = [
            f"{method} {path} HTTP/1.1",
            "Host: localhost",
            "Connection: close",
        ]
        if payload is not None:
            headers.append("Content-Type: application/json")
            headers.append(f"Content-Length: {len(body)}")
        raw_req = ("\r\n".join(headers) + "\r\n\r\n").encode("utf-8") + body
        sock = _InMemorySocket(raw_req)
        self.handler_cls(sock, ("127.0.0.1", 0), None)
        raw_resp = sock.raw_response()
        head, _, resp_body = raw_resp.partition(b"\r\n\r\n")
        status_line = head.split(b"\r\n", 1)[0].decode("utf-8")
        status_code = int(status_line.split(" ")[1])
        return status_code, resp_body.decode("utf-8")

    def test_end_to_end_api_flow(self) -> None:
        status, html = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("PulseFlow", html)

        status, health_raw = self._request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(health_raw)["status"], "ok")

        status, ov_raw = self._request("GET", "/api/overview")
        self.assertEqual(status, 200)
        self.assertIn("workspace", json.loads(ov_raw))

        # Reject invalid X post > 280 chars
        status, _ = self._request(
            "POST",
            "/api/posts",
            {
                "title": "Too long",
                "base_content": "a" * 300,
                "account_ids": ["acc-x"],
                "status": "Draft",
            },
        )
        self.assertEqual(status, 400)

        # Create valid scheduled post, reschedule, and publish immediately
        sched_iso = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        status, created_raw = self._request(
            "POST",
            "/api/posts",
            {
                "title": "API Test Launch",
                "base_content": "Launching our smart scheduler analytics suite!",
                "hashtags": ["#Launch", "#Analytics"],
                "account_ids": ["acc-linkedin", "acc-x"],
                "scheduled_at": sched_iso,
                "status": "Scheduled",
            },
        )
        self.assertEqual(status, 201)
        post_id = json.loads(created_raw)["post"]["id"]

        status, patched_raw = self._request(
            "PATCH",
            f"/api/posts/{post_id}",
            {"title": "API Test Launch Updated"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(patched_raw)["post"]["title"], "API Test Launch Updated")

        status, pub_raw = self._request("POST", f"/api/posts/{post_id}/publish-now", {})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(pub_raw)["status"], "Published")

        status, analytics_raw = self._request("GET", "/api/analytics")
        self.assertEqual(status, 200)
        analytics = json.loads(analytics_raw)
        self.assertGreater(analytics["totals"]["impressions"], 0)

        status, csv_raw = self._request("GET", "/api/analytics/export")
        self.assertEqual(status, 200)
        self.assertIn("Post ID,Title,Platform", csv_raw)

        status, opt_raw = self._request(
            "POST",
            "/api/smart/optimize",
            {"content": "3 analytics hacks to save time!", "platform": "linkedin", "tone": "engaging"},
        )
        self.assertEqual(status, 200)
        self.assertIn("suggested_hashtags", json.loads(opt_raw))

        status, del_raw = self._request("DELETE", f"/api/posts/{post_id}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(del_raw)["deleted"], post_id)


if __name__ == "__main__":
    unittest.main()
