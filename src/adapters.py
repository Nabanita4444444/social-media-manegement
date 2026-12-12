"""Social platform adapter interface, validation rules, and mock provider."""

from __future__ import annotations

import hashlib
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


PLATFORM_SPECS: dict[str, dict[str, Any]] = {
    "x": {
        "label": "X (Twitter)",
        "max_chars": 280,
        "supports_media": True,
        "max_hashtags": 5,
    },
    "linkedin": {
        "label": "LinkedIn",
        "max_chars": 3000,
        "supports_media": True,
        "max_hashtags": 10,
    },
    "instagram": {
        "label": "Instagram",
        "max_chars": 2200,
        "supports_media": True,
        "max_hashtags": 30,
    },
    "youtube": {
        "label": "YouTube Community",
        "max_chars": 5000,
        "supports_media": True,
        "max_hashtags": 15,
    },
}


@dataclass(frozen=True)
class PublishResult:
    """Result returned by a social platform adapter when publishing a post."""

    success: bool
    platform_post_id: str | None = None
    error_message: str = ""
    retryable: bool = False


@dataclass(frozen=True)
class MetricsSnapshot:
    """Engagement metrics fetched for a published platform post."""

    impressions: int
    reach: int
    likes: int
    comments: int
    shares: int
    clicks: int


class SocialPlatformAdapter(ABC):
    """Abstract interface for social platform integrations."""

    @abstractmethod
    def validate_content(self, platform: str, content: str, hashtags: list[str]) -> list[str]:
        """Return a list of validation errors (empty if valid)."""

    @abstractmethod
    def publish_post(
        self,
        *,
        platform: str,
        access_token: str,
        content: str,
        media_url: str = "",
    ) -> PublishResult:
        """Publish a post to the external social network."""

    @abstractmethod
    def fetch_metrics(
        self,
        *,
        platform: str,
        platform_post_id: str,
        followers_count: int,
        age_hours: float = 1.0,
    ) -> MetricsSnapshot:
        """Fetch engagement metrics for an already published post."""


def compose_full_text(content: str, hashtags: list[str]) -> str:
    """Combine post body and hashtags cleanly."""
    clean_body = (content or "").strip()
    normalized_tags = [
        tag if tag.startswith("#") else f"#{tag}"
        for tag in (t.strip() for t in hashtags)
        if tag
    ]
    if not normalized_tags:
        return clean_body
    return f"{clean_body}\n\n{' '.join(normalized_tags)}".strip()


class MockSocialAdapter(SocialPlatformAdapter):
    """Deterministic local adapter simulating real platform constraints and metrics."""

    def validate_content(self, platform: str, content: str, hashtags: list[str]) -> list[str]:
        errors: list[str] = []
        spec = PLATFORM_SPECS.get(platform)
        if not spec:
            return [f"Unsupported platform: {platform}"]

        full_text = compose_full_text(content, hashtags)
        if not full_text:
            errors.append("Post content cannot be empty.")
        if len(full_text) > spec["max_chars"]:
            errors.append(
                f"{spec['label']} limit is {spec['max_chars']} characters (got {len(full_text)})."
            )
        if len(hashtags) > spec["max_hashtags"]:
            errors.append(
                f"{spec['label']} supports at most {spec['max_hashtags']} hashtags."
            )
        return errors

    def publish_post(
        self,
        *,
        platform: str,
        access_token: str,
        content: str,
        media_url: str = "",
    ) -> PublishResult:
        if platform not in PLATFORM_SPECS:
            return PublishResult(
                success=False,
                error_message=f"Unsupported platform '{platform}'.",
                retryable=False,
            )
        if not access_token or access_token.startswith("expired_"):
            return PublishResult(
                success=False,
                error_message="Access token expired or missing. Please reconnect account.",
                retryable=False,
            )
        if "[FAIL_TRANSIENT]" in content:
            return PublishResult(
                success=False,
                error_message="Upstream rate limit / temporary 503 error.",
                retryable=True,
            )
        if "[FAIL_PERMANENT]" in content:
            return PublishResult(
                success=False,
                error_message="Content rejected by platform policy check.",
                retryable=False,
            )

        platform_post_id = f"{platform}_{uuid.uuid4().hex[:10]}"
        return PublishResult(success=True, platform_post_id=platform_post_id)

    def fetch_metrics(
        self,
        *,
        platform: str,
        platform_post_id: str,
        followers_count: int,
        age_hours: float = 1.0,
    ) -> MetricsSnapshot:
        seed = int(hashlib.sha256(platform_post_id.encode("utf-8")).hexdigest()[:8], 16)
        base_followers = max(followers_count, 500)
        growth_factor = min(1.0 + (max(age_hours, 0.25) / 24.0), 2.5)
        platform_boost = {
            "instagram": 0.42,
            "linkedin": 0.36,
            "x": 0.30,
            "youtube": 0.45,
        }.get(platform, 0.32)

        variance = 0.75 + ((seed % 50) / 100.0)
        impressions = int(base_followers * platform_boost * variance * growth_factor)
        reach = int(impressions * 0.78)
        likes = max(1, int(impressions * (0.045 + (seed % 30) / 1000.0)))
        comments = max(0, int(likes * 0.12))
        shares = max(0, int(likes * 0.18))
        clicks = max(0, int(impressions * 0.032))
        return MetricsSnapshot(
            impressions=impressions,
            reach=reach,
            likes=likes,
            comments=comments,
            shares=shares,
            clicks=clicks,
        )
